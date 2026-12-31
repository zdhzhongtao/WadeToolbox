using System.Text;
using NetPeek.Analysis.Adapters.Dataverse;
using NetPeek.Analysis.Archives;
using NetPeek.Analysis.Decompiler;
using NetPeek.Analysis.Diff;
using NetPeek.Analysis.Export;
using NetPeek.Analysis.Metadata;
using NetPeek.Analysis.Search;
using NetPeek.Core;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;
using NetPeek.Storage;

namespace NetPeek.Cli;

public static class CliRunner
{
    public static async Task<int> RunAsync(
        string[] args,
        TextWriter stdout,
        TextWriter stderr,
        IAnalysisCacheStore? cacheOverride = null,
        CancellationToken cancellationToken = default)
    {
        if (args.Length == 0 || args[0] is "-h" or "--help" or "help")
        {
            PrintHelp(stdout);
            return 0;
        }

        var cmd = args[0].ToLowerInvariant();
        return cmd switch
        {
            "compare" => await RunCompareAsync(args[1..], stdout, stderr, cacheOverride, cancellationToken).ConfigureAwait(false),
            "decompile" => await RunDecompileAsync(args[1..], stdout, stderr, cancellationToken).ConfigureAwait(false),
            "search" => await RunSearchAsync(args[1..], stdout, stderr, cacheOverride as ISearchIndexStore, cancellationToken).ConfigureAwait(false),
            "export" => await RunExportAsync(args[1..], stdout, stderr, cancellationToken).ConfigureAwait(false),
            "dataverse" => await RunDataverseAsync(args[1..], stdout, stderr, cacheOverride, cancellationToken).ConfigureAwait(false),
            "cache" => await RunCacheAsync(args[1..], stdout, stderr, cacheOverride, cancellationToken).ConfigureAwait(false),
            "--version" or "version" => PrintVersion(stdout),
            _ => Fail(stderr, $"Unknown command '{args[0]}'. Run 'netpeek --help' for usage.")
        };
    }

    private static async Task<int> RunCompareAsync(
        string[] args, TextWriter stdout, TextWriter stderr, IAnalysisCacheStore? cacheOverride, CancellationToken ct)
    {
        string? sourceAPath = null, sourceBPath = null, reportFormat = null, outputPath = null, cacheDbPath = null;
        bool useCache = true, verbose = false;
        int parallel = Math.Clamp(Environment.ProcessorCount, 2, 8);

        for (int i = 0; i < args.Length; i++)
        {
            var arg = args[i];
            switch (arg)
            {
                case "--report":
                    if (i + 1 >= args.Length) return Fail(stderr, "Missing value for --report. Expected 'html' or 'csv'.");
                    reportFormat = args[++i].ToLowerInvariant();
                    break;
                case "--out":
                    if (i + 1 >= args.Length) return Fail(stderr, "Missing value for --out.");
                    outputPath = args[++i];
                    break;
                case "--cache": useCache = true; break;
                case "--no-cache": useCache = false; break;
                case "--cache-db":
                    if (i + 1 >= args.Length) return Fail(stderr, "Missing value for --cache-db.");
                    cacheDbPath = args[++i];
                    break;
                case "--parallel":
                    if (i + 1 >= args.Length || !int.TryParse(args[++i], out var p) || p <= 0)
                        return Fail(stderr, "Invalid --parallel value. Expected a positive integer.");
                    parallel = p;
                    break;
                case "--verbose" or "-v": verbose = true; break;
                default:
                    if (arg.StartsWith('-')) return Fail(stderr, $"Unknown option: {arg}");
                    if (sourceAPath is null) sourceAPath = arg;
                    else if (sourceBPath is null) sourceBPath = arg;
                    else return Fail(stderr, $"Unexpected positional argument: {arg}");
                    break;
            }
        }

        if (string.IsNullOrWhiteSpace(sourceAPath) || string.IsNullOrWhiteSpace(sourceBPath))
            return Fail(stderr, "Usage: netpeek compare <sourceA> <sourceB> [--report html|csv --out <path>] [--parallel <N>] [--cache|--no-cache] [--verbose]");
        if (reportFormat is not null && reportFormat is not ("html" or "csv"))
            return Fail(stderr, $"Unsupported --report format '{reportFormat}'. Expected 'html' or 'csv'.");
        if (reportFormat is not null && string.IsNullOrWhiteSpace(outputPath))
            return Fail(stderr, "--out <path> is required when --report is specified.");

        bool ownsCache = cacheOverride is null && useCache;
        IAnalysisCacheStore? cache = cacheOverride ?? (useCache ? new SqliteAnalysisCacheStore(cacheDbPath) : null);

        try
        {
            var engine = new AssemblyComparisonEngine(new StaticMetadataReaderService(), new SafeArchiveExtractor(), cache);
            var exporter = new ComparisonReportExporter();

            IProgress<ComparisonProgress>? progress = verbose
                ? new Progress<ComparisonProgress>(p =>
                {
                    if (p.CompletedAssembly is not null)
                        stdout.WriteLine($"[{p.Completed}/{p.Total}] {p.CompletedAssembly.OverallDifference,-9} {p.CompletedAssembly.AssemblyName} ({p.CompletedAssembly.PrimaryCategory})");
                })
                : null;

            var report = await engine.CompareAsync(
                ComparisonSource.FromPath(sourceAPath), ComparisonSource.FromPath(sourceBPath),
                new ComparisonOptions { UseCache = useCache, MaxDegreeOfParallelism = parallel }, progress, ct).ConfigureAwait(false);

            var s = report.Summary;
            stdout.WriteLine($"NetPeek Compare Completed ({s.TotalDuration.TotalSeconds:F2}s) | Session: {report.SessionId}");
            stdout.WriteLine($"  Engine:   {report.EngineVersion} | Analysis: {report.AnalysisVersion}");
            stdout.WriteLine($"  Source A: {report.SourceA.Path}");
            stdout.WriteLine($"  Source B: {report.SourceB.Path}");
            stdout.WriteLine($"  Summary:  Paired={s.TotalAssembliesPaired}, Modified={s.ModifiedAssemblies}, Added={s.AddedAssemblies}, Removed={s.RemovedAssemblies}, Noise={s.CompilationNoiseAssemblies}, Unchanged={s.UnchangedAssemblies}, Unknown={s.UnknownAssemblies}, Heuristic={s.HeuristicCount}, Failures={s.FailureCount}");
            stdout.WriteLine($"  Cache:    L1 Hash Hits={s.L1HashCacheHits}, L3 IL Hits={s.L3IlCacheHits}");
            stdout.WriteLine($"  ExitCode: {report.ExitCode}");

            if (reportFormat is not null && outputPath is not null)
            {
                if (reportFormat == "html") await exporter.ExportHtmlAsync(report, outputPath, ct).ConfigureAwait(false);
                else await exporter.ExportCsvAsync(report, outputPath, ct).ConfigureAwait(false);
                stdout.WriteLine($"  Report:   {Path.GetFullPath(outputPath)}");
            }
            return report.ExitCode;
        }
        catch (Exception ex) { stderr.WriteLine($"ERROR: {ex.Message}"); return 2; }
        finally { if (ownsCache && cache is not null) await cache.DisposeAsync().ConfigureAwait(false); }
    }

    private static async Task<int> RunDecompileAsync(string[] args, TextWriter stdout, TextWriter stderr, CancellationToken ct)
    {
        string? asmPath = null, typeFilter = null, outPath = null;
        var lang = DecompileLanguage.CSharp;

        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--type":
                    if (i + 1 >= args.Length) return Fail(stderr, "Missing value for --type.");
                    typeFilter = args[++i];
                    break;
                case "--lang":
                    if (i + 1 >= args.Length) return Fail(stderr, "Missing value for --lang. Expected 'cs' or 'il'.");
                    var langVal = args[++i].ToLowerInvariant();
                    lang = langVal switch
                    {
                        "cs" or "csharp" => DecompileLanguage.CSharp,
                        "il" => DecompileLanguage.IL,
                        _ => (DecompileLanguage)(-1)
                    };
                    if ((int)lang == -1)
                        return Fail(stderr, $"Unsupported --lang value '{langVal}'. Expected 'cs' or 'il'.");
                    break;
                case "--out":
                    if (i + 1 >= args.Length) return Fail(stderr, "Missing value for --out.");
                    outPath = args[++i];
                    break;
                default:
                    if (asmPath is null && !args[i].StartsWith('-')) asmPath = args[i];
                    else return Fail(stderr, $"Unexpected argument: {args[i]}");
                    break;
            }
        }

        if (string.IsNullOrWhiteSpace(asmPath) || !File.Exists(asmPath))
            return Fail(stderr, "Usage: netpeek decompile <assemblyPath> [--type <FullName>] [--lang cs|il] [--out <file>]");

        try
        {
            var decompiler = new IcsDecompilerService();
            DecompileResult res;
            if (!string.IsNullOrWhiteSpace(typeFilter))
            {
                var asm = await new StaticMetadataReaderService().ReadAssemblyAsync(asmPath, new AssemblyReadOptions { ComputeNormalizedIL = false, ComputeResourceHashes = false }, ct).ConfigureAwait(false);
                var target = asm.AllTypes.FirstOrDefault(t => t.FullName.Equals(typeFilter, StringComparison.OrdinalIgnoreCase) || t.Name.Equals(typeFilter, StringComparison.OrdinalIgnoreCase));
                if (target is null) return Fail(stderr, $"Type '{typeFilter}' not found in '{asmPath}'.");
                res = await decompiler.DecompileTypeAsync(target.ModuleFilePath, target.MetadataToken, lang, cancellationToken: ct).ConfigureAwait(false);
            }
            else
            {
                res = await decompiler.DecompileAssemblyHeaderAsync(asmPath, lang, cancellationToken: ct).ConfigureAwait(false);
            }

            if (!string.IsNullOrWhiteSpace(outPath))
            {
                var dir = Path.GetDirectoryName(Path.GetFullPath(outPath));
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                await File.WriteAllTextAsync(outPath, res.Code, new UTF8Encoding(false), ct).ConfigureAwait(false);
                stdout.WriteLine($"Decompiled ({lang}) -> {Path.GetFullPath(outPath)}");
            }
            else
            {
                stdout.WriteLine(res.Code);
            }
            return res.Succeeded ? 0 : 2;
        }
        catch (Exception ex) { return Fail(stderr, $"Decompile failed: {ex.Message}"); }
    }

    private static async Task<int> RunSearchAsync(
        string[] args, TextWriter stdout, TextWriter stderr, ISearchIndexStore? indexOverride, CancellationToken ct)
    {
        string? targetPath = null, queryText = null;
        var kind = SearchEntityKind.All;
        int limit = 50;

        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--kind":
                    if (i + 1 >= args.Length) return Fail(stderr, "Missing value for --kind.");
                    var kindRaw = args[++i];
                    if (!Enum.TryParse<SearchEntityKind>(kindRaw, true, out kind))
                        return Fail(stderr, $"Invalid --kind value '{kindRaw}'. Expected all|type|member|stringliteral|decompiledcode.");
                    break;
                case "--limit":
                    if (i + 1 >= args.Length || !int.TryParse(args[++i], out var l) || l <= 0)
                        return Fail(stderr, "Invalid --limit value. Expected a positive integer.");
                    limit = l;
                    break;
                default:
                    if (args[i].StartsWith('-')) return Fail(stderr, $"Unknown option: {args[i]}");
                    if (targetPath is null) targetPath = args[i];
                    else if (queryText is null) queryText = args[i];
                    else return Fail(stderr, $"Unexpected argument: {args[i]}");
                    break;
            }
        }

        if (string.IsNullOrWhiteSpace(targetPath) || string.IsNullOrWhiteSpace(queryText))
            return Fail(stderr, "Usage: netpeek search <assemblyOrDir> <query> [--kind all|type|member|stringliteral] [--limit N]");

        var files = Directory.Exists(targetPath)
            ? Directory.EnumerateFiles(targetPath, "*.*", SearchOption.AllDirectories)
                .Where(f => Path.GetExtension(f).ToLowerInvariant() is ".dll" or ".exe" or ".netmodule")
                .ToList()
            : File.Exists(targetPath) ? [targetPath] : new List<string>();
        if (files.Count == 0) return Fail(stderr, $"No assemblies found at '{targetPath}'.");

        bool ownsStore = indexOverride is null;
        var store = indexOverride ?? new SqliteAnalysisCacheStore();
        try
        {
            var reader = new StaticMetadataReaderService();
            var refAnalyzer = new StaticReferenceAnalyzer();

            foreach (var f in files)
            {
                var asm = await reader.ReadAssemblyAsync(f, new AssemblyReadOptions { ComputeNormalizedIL = false, ComputeResourceHashes = false }, ct).ConfigureAwait(false);
                if (asm.LoadStatus != AssemblyLoadStatus.Succeeded) continue;
                if (!await store.IsIndexedAsync(asm.FileHash, VersionInfo.SearchIndexVersion, ct).ConfigureAwait(false))
                {
                    var doc = await refAnalyzer.AnalyzeAssemblyAsync(asm, ct).ConfigureAwait(false);
                    await store.IndexAssemblyAsync(doc, VersionInfo.SearchIndexVersion, ct).ConfigureAwait(false);
                }
            }

            var hits = await store.SearchAsync(new SearchQuery(queryText, kind, Limit: limit), ct).ConfigureAwait(false);
            stdout.WriteLine($"Search '{queryText}' ({kind}): {hits.Count} hit(s)");
            foreach (var h in hits)
                stdout.WriteLine($"  [{h.Kind}] {h.AssemblyName} | {h.ContainerName} :: {h.DisplayName}");
            return 0;
        }
        catch (Exception ex) { return Fail(stderr, $"Search failed: {ex.Message}"); }
        finally { if (ownsStore && store is IAsyncDisposable d) await d.DisposeAsync().ConfigureAwait(false); }
    }

    private static async Task<int> RunExportAsync(string[] args, TextWriter stdout, TextWriter stderr, CancellationToken ct)
    {
        string? asmPath = null, outDir = null, nsFilter = null, typeFilter = null;
        bool genProj = true;

        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--out" when i + 1 < args.Length: outDir = args[++i]; break;
                case "--namespace" when i + 1 < args.Length: nsFilter = args[++i]; break;
                case "--type" when i + 1 < args.Length: typeFilter = args[++i]; break;
                case "--no-proj": genProj = false; break;
                default:
                    if (asmPath is null && !args[i].StartsWith('-')) asmPath = args[i];
                    else return Fail(stderr, $"Unexpected argument: {args[i]}");
                    break;
            }
        }

        if (string.IsNullOrWhiteSpace(asmPath) || string.IsNullOrWhiteSpace(outDir))
            return Fail(stderr, "Usage: netpeek export <assemblyPath> --out <dir> [--namespace <ns>] [--type <FullName>] [--no-proj]");

        try
        {
            var asm = await new StaticMetadataReaderService().ReadAssemblyAsync(asmPath, new AssemblyReadOptions { ComputeNormalizedIL = false, ComputeResourceHashes = false }, ct).ConfigureAwait(false);
            if (asm.LoadStatus != AssemblyLoadStatus.Succeeded)
                return Fail(stderr, $"Cannot load assembly '{asmPath}': {asm.DiagnosticMessage}");

            var scope = !string.IsNullOrWhiteSpace(typeFilter) ? CodeExportScope.Type
                : !string.IsNullOrWhiteSpace(nsFilter) ? CodeExportScope.Namespace
                : CodeExportScope.Assembly;

            int? tok = null;
            if (scope == CodeExportScope.Type)
            {
                var found = asm.AllTypes.FirstOrDefault(t => t.FullName.Equals(typeFilter, StringComparison.OrdinalIgnoreCase) || t.Name.Equals(typeFilter, StringComparison.OrdinalIgnoreCase));
                if (found is null) return Fail(stderr, $"Type '{typeFilter}' not found.");
                tok = found.MetadataToken;
            }

            var exporter = new CodeExporterService(new IcsDecompilerService());
            var result = await exporter.ExportAsync(asm, new CodeExportOptions(outDir, scope, nsFilter, tok, genProj), cancellationToken: ct).ConfigureAwait(false);
            stdout.WriteLine($"Exported {result.ExportedFileCount} file(s) to {result.OutputDirectory} ({result.Elapsed.TotalSeconds:F2}s)");
            if (result.SolutionPath is not null) stdout.WriteLine($"  SLN:    {result.SolutionPath}");
            if (result.ProjectPath is not null) stdout.WriteLine($"  CSPROJ: {result.ProjectPath}");
            if (result.Failures.Count > 0) stdout.WriteLine($"  Failures: {result.Failures.Count} (see EXPORT-FAILURES.txt)");
            return result.Failures.Count > 0 ? 2 : 0;
        }
        catch (Exception ex) { return Fail(stderr, $"Export failed: {ex.Message}"); }
    }

    private static async Task<int> RunDataverseAsync(
        string[] args, TextWriter stdout, TextWriter stderr, IAnalysisCacheStore? cacheOverride, CancellationToken ct)
    {
        if (args.Length < 2)
            return Fail(stderr, "Usage:\n  netpeek dataverse inspect <solutionZip|unpackedDir|pluginDll>\n  netpeek dataverse compare <solutionA> <solutionB>");

        var sub = args[0].ToLowerInvariant();
        var reader = new StaticMetadataReaderService();
        var extractor = new SafeArchiveExtractor();
        var cmp = new AssemblyComparisonEngine(reader, extractor, cacheOverride);
        var dv = new DataverseAnalyzer(extractor, cmp);

        try
        {
            if (sub == "inspect")
            {
                var target = args[1];
                if (File.Exists(target) && Path.GetExtension(target).Equals(".dll", StringComparison.OrdinalIgnoreCase))
                {
                    var types = await dv.AnalyzePluginAssemblyAsync(target, ct).ConfigureAwait(false);
                    stdout.WriteLine($"Dataverse Plugin DLL: {target} ({types.Count} relevant types)");
                    foreach (var t in types)
                        stdout.WriteLine($"  [{t.Role}] {t.FullName} (StaticUsages={t.StaticUsages.Count})");
                    return 0;
                }

                var sol = await dv.AnalyzeSolutionAsync(target, cancellationToken: ct).ConfigureAwait(false);
                stdout.WriteLine($"Dataverse Solution: {sol.UniqueName} v{sol.Version} (Managed={sol.IsManaged?.ToString() ?? "Unknown"})");
                stdout.WriteLine($"  PluginAssemblies: {sol.PluginAssemblies.Count}");
                foreach (var pa in sol.PluginAssemblies)
                    stdout.WriteLine($"    - {pa.Name} v{pa.Version} ({pa.RegisteredPluginTypes.Count} registered types, Resolved={pa.ExtractedFilePath is not null})");
                stdout.WriteLine($"  AnalyzedPluginTypes: {sol.AnalyzedPluginTypes.Count} (IPlugin={sol.AnalyzedPluginTypes.Count(t => t.Role == DataversePluginRole.IPlugin)}, CodeActivity={sol.AnalyzedPluginTypes.Count(t => t.Role == DataversePluginRole.CodeActivity)})");
                stdout.WriteLine($"  SdkMessageProcessingSteps: {sol.Steps.Count} (Images={sol.Steps.Sum(s => s.Images.Count)}, UnknownMsg={sol.Steps.Count(s => s.Confidence == AnalysisConfidence.Unknown)})");
                foreach (var st in sol.Steps)
                    stdout.WriteLine($"    - [{st.StageName}/{st.ModeName}] {st.MessageName} on {st.PrimaryEntity} -> {st.PluginTypeName} (Images={st.Images.Count}, UnsecCfg={st.MaskedUnsecureConfig})");
                if (sol.Diagnostics.Count > 0)
                    stdout.WriteLine($"  Diagnostics: {sol.Diagnostics.Count}");
                return sol.Steps.Any(s => s.Confidence == AnalysisConfidence.Unknown) ? 3 : 0;
            }

            if (sub == "compare" && args.Length >= 3)
            {
                var rep = await dv.CompareSolutionsAsync(args[1], args[2], cancellationToken: ct).ConfigureAwait(false);
                stdout.WriteLine($"Dataverse Solution Compare: {rep.SolutionA.UniqueName} v{rep.SolutionA.Version} vs {rep.SolutionB.UniqueName} v{rep.SolutionB.Version}");
                stdout.WriteLine($"  DLL Code Diffs: {rep.AssemblyCodeReport.Summary.ModifiedAssemblies} modified / {rep.AssemblyCodeReport.Summary.AddedAssemblies} added / {rep.AssemblyCodeReport.Summary.RemovedAssemblies} removed");
                stdout.WriteLine($"  Step Config Diffs: {rep.StepDifferences.Count}");
                foreach (var sd in rep.StepDifferences)
                    stdout.WriteLine($"    [{sd.DifferenceType}] {sd.StepName} | {sd.ChangeField}: {sd.OldValue ?? "∅"} -> {sd.NewValue ?? "∅"}");
                stdout.WriteLine($"  ExitCode: {rep.ExitCode}");
                return rep.ExitCode;
            }

            return Fail(stderr, "Usage: netpeek dataverse inspect <path> | compare <solA> <solB>");
        }
        catch (Exception ex) { return Fail(stderr, $"Dataverse command failed: {ex.Message}"); }
    }

    private static async Task<int> RunCacheAsync(
        string[] args, TextWriter stdout, TextWriter stderr, IAnalysisCacheStore? cacheOverride, CancellationToken ct)
    {
        bool clear = args.Contains("--clear");
        bool owns = cacheOverride is null;
        var cache = cacheOverride ?? new SqliteAnalysisCacheStore();
        try
        {
            if (clear)
            {
                await cache.ClearAllAsync(ct).ConfigureAwait(false);
                stdout.WriteLine("NetPeek cache cleared.");
                return 0;
            }

            var stats = await cache.GetStatsAsync(ct).ConfigureAwait(false);
            stdout.WriteLine($"Cache DB:    {stats.DatabasePath}");
            stdout.WriteLine($"Size:        {stats.DatabaseSizeBytes / (1024.0 * 1024):F2} MB");
            stdout.WriteLine($"FileHashes:  {stats.FileHashEntryCount}");
            stdout.WriteLine($"Assemblies:  {stats.AssemblyCacheCount}");
            stdout.WriteLine($"Sessions:    {stats.ComparisonSessionCount}");
            return 0;
        }
        catch (Exception ex) { return Fail(stderr, $"Cache command failed: {ex.Message}"); }
        finally { if (owns) await cache.DisposeAsync().ConfigureAwait(false); }
    }

    private static int PrintVersion(TextWriter stdout)
    {
        stdout.WriteLine($"NetPeek {VersionInfo.AppVersion} ({VersionInfo.EngineVersion} / {VersionInfo.AnalysisVersion})");
        return 0;
    }

    private static int Fail(TextWriter stderr, string msg) { stderr.WriteLine(msg); return 2; }

    private static void PrintHelp(TextWriter stdout)
    {
        stdout.WriteLine("""
NetPeek CLI — .NET Assembly Static Analysis, Comparison & Dataverse Engine

Commands:
  netpeek compare <sourceA> <sourceB> [--report html|csv --out <path>] [--parallel <N>] [--cache|--no-cache] [--verbose]
  netpeek decompile <assemblyPath> [--type <FullName>] [--lang cs|il] [--out <file>]
  netpeek search <assemblyOrDir> <query> [--kind all|type|member|stringliteral] [--limit N]
  netpeek export <assemblyPath> --out <dir> [--namespace <ns>] [--type <FullName>] [--no-proj]
  netpeek dataverse inspect <solutionZip|unpackedDir|pluginDll>
  netpeek dataverse compare <solutionA> <solutionB>
  netpeek cache [--stats | --clear]
  netpeek --version

Exit Codes (priority 2 > 3 > 1 > 0):
  0  Success, no semantic code/step changes
  1  Success, differences detected
  2  Execution or analysis failure
  3  Unknown items present
""");
    }
}
