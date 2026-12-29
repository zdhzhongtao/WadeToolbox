using NetPeek.Analysis.Archives;
using NetPeek.Analysis.Diff;
using NetPeek.Analysis.Metadata;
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
            "cache" => await RunCacheAsync(args[1..], stdout, stderr, cacheOverride, cancellationToken).ConfigureAwait(false),
            "--version" or "version" => PrintVersion(stdout),
            _ => Fail(stderr, $"Unknown command '{args[0]}'. Run 'netpeek --help' for usage.")
        };
    }

    private static async Task<int> RunCompareAsync(
        string[] args,
        TextWriter stdout,
        TextWriter stderr,
        IAnalysisCacheStore? cacheOverride,
        CancellationToken ct)
    {
        string? sourceAPath = null;
        string? sourceBPath = null;
        string? reportFormat = null;
        string? outputPath = null;
        string? cacheDbPath = null;
        bool useCache = true;
        bool verbose = false;
        int parallel = Math.Clamp(Environment.ProcessorCount, 2, 8);

        for (int i = 0; i < args.Length; i++)
        {
            var arg = args[i];
            switch (arg)
            {
                case "--report" when i + 1 < args.Length:
                    reportFormat = args[++i].ToLowerInvariant();
                    break;
                case "--out" when i + 1 < args.Length:
                    outputPath = args[++i];
                    break;
                case "--cache":
                    useCache = true;
                    break;
                case "--no-cache":
                    useCache = false;
                    break;
                case "--cache-db" when i + 1 < args.Length:
                    cacheDbPath = args[++i];
                    break;
                case "--parallel" when i + 1 < args.Length && int.TryParse(args[++i], out var p) && p > 0:
                    parallel = p;
                    break;
                case "--verbose" or "-v":
                    verbose = true;
                    break;
                default:
                    if (arg.StartsWith('-'))
                        return Fail(stderr, $"Unknown option: {arg}");
                    if (sourceAPath is null) sourceAPath = arg;
                    else if (sourceBPath is null) sourceBPath = arg;
                    else return Fail(stderr, $"Unexpected positional argument: {arg}");
                    break;
            }
        }

        if (string.IsNullOrWhiteSpace(sourceAPath) || string.IsNullOrWhiteSpace(sourceBPath))
            return Fail(stderr, "Usage: netpeek compare <sourceA> <sourceB> [--report html|csv --out <path>] [--cache|--no-cache] [--verbose]");

        if (reportFormat is not null && reportFormat is not ("html" or "csv"))
            return Fail(stderr, $"Unsupported --report format '{reportFormat}'. Expected 'html' or 'csv'.");

        if (reportFormat is not null && string.IsNullOrWhiteSpace(outputPath))
            return Fail(stderr, "--out <path> is required when --report is specified.");

        bool ownsCache = cacheOverride is null && useCache;
        IAnalysisCacheStore? cache = cacheOverride ?? (useCache ? new SqliteAnalysisCacheStore(cacheDbPath) : null);

        try
        {
            var reader = new StaticMetadataReaderService();
            var extractor = new SafeArchiveExtractor();
            var engine = new AssemblyComparisonEngine(reader, extractor, cache);
            var exporter = new ComparisonReportExporter();

            var srcA = ComparisonSource.FromPath(sourceAPath);
            var srcB = ComparisonSource.FromPath(sourceBPath);
            var opts = new ComparisonOptions
            {
                UseCache = useCache,
                MaxDegreeOfParallelism = parallel
            };

            IProgress<ComparisonProgress>? progress = verbose
                ? new Progress<ComparisonProgress>(p =>
                {
                    if (p.CompletedAssembly is not null)
                        stdout.WriteLine($"[{p.Completed}/{p.Total}] {p.CompletedAssembly.OverallDifference,-9} {p.CompletedAssembly.AssemblyName} ({p.CompletedAssembly.PrimaryCategory})");
                })
                : null;

            var report = await engine.CompareAsync(srcA, srcB, opts, progress, ct).ConfigureAwait(false);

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
                var swRep = System.Diagnostics.Stopwatch.StartNew();
                if (reportFormat == "html")
                    await exporter.ExportHtmlAsync(report, outputPath, ct).ConfigureAwait(false);
                else
                    await exporter.ExportCsvAsync(report, outputPath, ct).ConfigureAwait(false);
                swRep.Stop();
                stdout.WriteLine($"  Report:   {Path.GetFullPath(outputPath)} ({swRep.ElapsedMilliseconds} ms)");
            }

            return report.ExitCode;
        }
        catch (Exception ex)
        {
            stderr.WriteLine($"ERROR: {ex.Message}");
            return 2;
        }
        finally
        {
            if (ownsCache && cache is not null)
                await cache.DisposeAsync().ConfigureAwait(false);
        }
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
        catch (Exception ex)
        {
            stderr.WriteLine($"Cache command failed: {ex.Message}");
            return 2;
        }
        finally
        {
            if (owns) await cache.DisposeAsync().ConfigureAwait(false);
        }
    }

    private static int PrintVersion(TextWriter stdout)
    {
        stdout.WriteLine($"NetPeek {VersionInfo.AppVersion} ({VersionInfo.EngineVersion} / {VersionInfo.AnalysisVersion})");
        return 0;
    }

    private static int Fail(TextWriter stderr, string msg)
    {
        stderr.WriteLine(msg);
        return 2;
    }

    private static void PrintHelp(TextWriter stdout)
    {
        stdout.WriteLine("""
NetPeek CLI — .NET Assembly Static Analysis & Comparison Engine

Commands:
  netpeek compare <sourceA> <sourceB> [options]
    --report html|csv   Export comparison report
    --out <path>        Report output file path
    --cache             Enable persistent SQLite cache (default)
    --no-cache          Bypass SQLite cache
    --parallel <N>      Max parallel workers
    --verbose, -v       Print per-assembly progress

  netpeek cache [--stats | --clear]
  netpeek --version

Exit Codes (priority 2 > 3 > 1 > 0):
  0  Success, no semantic code changes
  1  Success, semantic differences detected
  2  Execution or analysis failure
  3  Unknown items present (missing .netmodule, corrupt IL, archive limit)
""");
    }
}
