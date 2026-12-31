using System.Collections.Concurrent;
using System.Diagnostics;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Security.Cryptography;
using Microsoft.Extensions.Logging;
using NetPeek.Analysis.Metadata;
using NetPeek.Core;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Diff;

/// <summary>
/// 7-layer progressive assembly comparison engine:
///   L1: File pairing (relative path + Assembly Identity fallback)
///   L2: Multi-module SHA-256 hash fast-path (missing .netmodule => Unknown)
///   L3: Full Assembly/Type/Field/Property/Event/Attribute/PInvoke/Resource(content hash) Metadata Diff
///   L4: 4-step deterministic Member Pairing (Exact -> Single Same-Name Heuristic -> Unique IL Hash Heuristic -> Added/Removed)
///   L5: Normalized IL Hash comparison + Compilation Noise isolation
///   L6: Method-level Difference Tree
///   (L7 C# Decompilation is strictly On-Demand in UI, never run upfront!)
/// </summary>
public sealed class AssemblyComparisonEngine : IAssemblyComparisonEngine
{
    private static readonly HashSet<string> SupportedBinaryExts = new(StringComparer.OrdinalIgnoreCase)
    {
        ".dll", ".exe", ".netmodule"
    };

    private readonly IMetadataReaderService _metadataReader;
    private readonly ISafeArchiveExtractor _archiveExtractor;
    private readonly IAnalysisCacheStore? _cacheStore;
    private readonly ILogger<AssemblyComparisonEngine>? _logger;

    public AssemblyComparisonEngine(
        IMetadataReaderService metadataReader,
        ISafeArchiveExtractor archiveExtractor,
        IAnalysisCacheStore? cacheStore = null,
        ILogger<AssemblyComparisonEngine>? logger = null)
    {
        _metadataReader = metadataReader;
        _archiveExtractor = archiveExtractor;
        _cacheStore = cacheStore;
        _logger = logger;
    }

    public async Task<ComparisonReportModel> CompareAsync(
        ComparisonSource sourceA,
        ComparisonSource sourceB,
        ComparisonOptions? options = null,
        IProgress<ComparisonProgress>? progress = null,
        CancellationToken cancellationToken = default)
    {
        options ??= new ComparisonOptions();
        var swTotal = Stopwatch.StartNew();
        var sessionId = Guid.NewGuid().ToString("N")[..16];
        var optionsHash = options.ComputeOptionsHash();

        var failures = new ConcurrentBag<ComparisonFailure>();
        var disposables = new List<IAsyncDisposable>();
        bool anyUnknown = false;
        bool succeeded = false;

        try
        {
            if (options.UseCache && _cacheStore is not null)
                await _cacheStore.InitializeAsync(cancellationToken).ConfigureAwait(false);

            progress?.Report(new ComparisonProgress("Discovering inputs", 0, 1, sourceA.DisplayName));

            var swPair = Stopwatch.StartNew();
            var (filesA, unkA) = await ResolveSourceFilesAsync("A", sourceA, options, disposables, failures, cancellationToken).ConfigureAwait(false);
            var (filesB, unkB) = await ResolveSourceFilesAsync("B", sourceB, options, disposables, failures, cancellationToken).ConfigureAwait(false);
            if (unkA || unkB) anyUnknown = true;

            var pairs = PairFiles(filesA, filesB, sourceA.Kind == ComparisonSourceKind.File && sourceB.Kind == ComparisonSourceKind.File);
            swPair.Stop();

            int totalPairs = pairs.Count;
            int completed = 0;
            int l1Hits = 0, l3Hits = 0;

            var swDeep = Stopwatch.StartNew();
            var results = new ConcurrentBag<AssemblyComparisonItem>();

            await Parallel.ForEachAsync(
                pairs,
                new ParallelOptions
                {
                    MaxDegreeOfParallelism = Math.Max(1, options.MaxDegreeOfParallelism),
                    CancellationToken = cancellationToken
                },
                async (pair, ct) =>
                {
                    AssemblyComparisonItem item;
                    try
                    {
                        item = await ComparePairAsync(pair, options, optionsHash, failures,
                            () => Interlocked.Increment(ref l1Hits),
                            () => Interlocked.Increment(ref l3Hits),
                            ct).ConfigureAwait(false);
                    }
                    catch (OperationCanceledException)
                    {
                        throw;
                    }
                    catch (Exception ex)
                    {
                        _logger?.LogError(ex, "Unexpected error comparing pair {Name}", pair.DisplayName);
                        failures.Add(new ComparisonFailure("Both", pair.RelativePathA ?? pair.RelativePathB ?? pair.DisplayName,
                            pair.FullPathA ?? pair.FullPathB ?? "", "ComparisonError", ex.Message, true));
                        item = new AssemblyComparisonItem(
                            pair.DisplayName, pair.RelativePathA, pair.RelativePathB, pair.FullPathA, pair.FullPathB,
                            DifferenceType.Unknown, ChangeCategory.Binary, AnalysisConfidence.Unknown, AnalysisStatus.Failed,
                            ex.Message, 0, 0, 0, 0, 1,
                            [
                                new DifferenceModel(
                                    Guid.NewGuid().ToString("N")[..10], DifferenceType.Unknown, pair.DisplayName,
                                    pair.RelativePathA, pair.RelativePathB, pair.FullPathA, pair.FullPathB,
                                    null, null, null, null, null, ChangeCategory.Binary,
                                    $"Analysis error: {ex.Message}", null, null, AnalysisConfidence.Unknown, AnalysisStatus.Failed)
                            ]);
                    }

                    results.Add(item);
                    int done = Interlocked.Increment(ref completed);
                    progress?.Report(new ComparisonProgress("Comparing assemblies", done, totalPairs, item.AssemblyName, item));
                }).ConfigureAwait(false);

            swDeep.Stop();
            swTotal.Stop();

            var orderedAssemblies = results
                .OrderBy(a => SortOrder(a.OverallDifference))
                .ThenBy(a => a.AssemblyName, StringComparer.OrdinalIgnoreCase)
                .ToList();

            var failureList = failures.OrderBy(f => f.SourceSide).ThenBy(f => f.RelativePath, StringComparer.OrdinalIgnoreCase).ToList();

            int addedAsm = orderedAssemblies.Count(a => a.OverallDifference == DifferenceType.Added);
            int removedAsm = orderedAssemblies.Count(a => a.OverallDifference == DifferenceType.Removed);
            int modifiedAsm = orderedAssemblies.Count(a => a.OverallDifference == DifferenceType.Modified && a.PrimaryCategory != ChangeCategory.CompilationNoise);
            int noiseAsm = orderedAssemblies.Count(a => a.OverallDifference == DifferenceType.Modified && a.PrimaryCategory == ChangeCategory.CompilationNoise);
            int unchangedAsm = orderedAssemblies.Count(a => a.OverallDifference == DifferenceType.Unchanged);
            int unknownAsm = orderedAssemblies.Count(a => a.OverallDifference == DifferenceType.Unknown);
            int totalDiffs = orderedAssemblies.Sum(a => a.Differences.Count);
            int heuristicCount = orderedAssemblies.Sum(a => a.Differences.Count(d => d.Confidence == AnalysisConfidence.Heuristic));
            if (unknownAsm > 0 || orderedAssemblies.Any(a => a.UnknownCount > 0)) anyUnknown = true;

            // Strict CLI exit code priority: 2 (Failure) > 3 (Unknown) > 1 (Real Changes) > 0 (No Code Changes)
            int exitCode;
            if (failureList.Count > 0 || orderedAssemblies.Any(a => a.Status == AnalysisStatus.Failed))
                exitCode = 2;
            else if (anyUnknown)
                exitCode = 3;
            else if (addedAsm > 0 || removedAsm > 0 || modifiedAsm > 0)
                exitCode = 1;
            else
                exitCode = 0;

            var summary = new ComparisonSummary(
                orderedAssemblies.Count,
                addedAsm, removedAsm, modifiedAsm, noiseAsm, unchangedAsm, unknownAsm,
                totalDiffs, heuristicCount, failureList.Count,
                l1Hits, l3Hits,
                swTotal.Elapsed, swPair.Elapsed, swDeep.Elapsed);

            var finalAssemblies = options.IncludeUnchangedInReport
                ? orderedAssemblies
                : orderedAssemblies.Where(a => a.OverallDifference != DifferenceType.Unchanged).ToList();

            var retainedDirs = options.KeepExtractedArchives
                ? disposables.OfType<ArchiveExtractionResult>()
                    .Select(d => d.WorkspaceDirectory)
                    .Where(p => !string.IsNullOrEmpty(p))
                    .Distinct(StringComparer.OrdinalIgnoreCase)
                    .ToList()
                : null;

            var report = new ComparisonReportModel(
                sessionId, sourceA, sourceB,
                VersionInfo.EngineVersion, VersionInfo.AnalysisVersion,
                DateTimeOffset.UtcNow, options, summary, exitCode,
                finalAssemblies, failureList, retainedDirs);

            if (options.UseCache && _cacheStore is not null)
            {
                try { await _cacheStore.SaveComparisonSessionAsync(report, cancellationToken).ConfigureAwait(false); }
                catch (Exception ex) { _logger?.LogWarning(ex, "Failed to persist comparison session {SessionId}", sessionId); }
            }

            succeeded = true;
            return report;
        }
        finally
        {
            if (!(succeeded && options.KeepExtractedArchives))
            {
                foreach (var d in disposables)
                    await d.DisposeAsync().ConfigureAwait(false);
            }
        }
    }

    private sealed record SourceBinaryFile(string RelativePath, string FullPath, string FileName);
    private sealed record FilePair(
        string DisplayName,
        string? RelativePathA,
        string? FullPathA,
        string? RelativePathB,
        string? FullPathB,
        bool IsHeuristicRename);

    private async Task<(List<SourceBinaryFile> Files, bool HadUnknown)> ResolveSourceFilesAsync(
        string side,
        ComparisonSource source,
        ComparisonOptions options,
        List<IAsyncDisposable> disposables,
        ConcurrentBag<ComparisonFailure> failures,
        CancellationToken ct)
    {
        var list = new List<SourceBinaryFile>();
        if (source.Kind == ComparisonSourceKind.File)
        {
            if (!File.Exists(source.Path))
            {
                failures.Add(new ComparisonFailure(side, source.DisplayName, source.Path, "FileNotFound", $"File not found: {source.Path}", false));
                return (list, false);
            }
            list.Add(new SourceBinaryFile(Path.GetFileName(source.Path), Path.GetFullPath(source.Path), Path.GetFileName(source.Path)));
            return (list, false);
        }

        if (source.Kind == ComparisonSourceKind.Directory)
        {
            if (!Directory.Exists(source.Path))
            {
                failures.Add(new ComparisonFailure(side, source.DisplayName, source.Path, "DirectoryNotFound", $"Directory not found: {source.Path}", false));
                return (list, false);
            }
            var root = Path.GetFullPath(source.Path);
            foreach (var f in Directory.EnumerateFiles(root, "*.*", SearchOption.AllDirectories))
            {
                ct.ThrowIfCancellationRequested();
                var ext = Path.GetExtension(f);
                if (!SupportedBinaryExts.Contains(ext)) continue;
                var rel = Path.GetRelativePath(root, f).Replace('\\', '/');
                list.Add(new SourceBinaryFile(rel, f, Path.GetFileName(f)));
            }
            return (list, false);
        }

        // Archive (.zip / .nupkg / Dataverse Solution ZIP)
        var extracted = await _archiveExtractor.ExtractAssembliesAsync(source.Path, options.ArchiveSecurity, ct).ConfigureAwait(false);
        disposables.Add(extracted);
        foreach (var f in extracted.Failures)
            failures.Add(f with { SourceSide = side });
        foreach (var e in extracted.Entries)
            list.Add(new SourceBinaryFile(e.RelativePath, e.ExtractedFilePath, Path.GetFileName(e.ExtractedFilePath)));

        return (list, extracted.HadUnknownLimitHit);
    }

    private static List<FilePair> PairFiles(List<SourceBinaryFile> filesA, List<SourceBinaryFile> filesB, bool isDirectSingleFileCompare)
    {
        var pairs = new List<FilePair>();

        if (isDirectSingleFileCompare && filesA.Count == 1 && filesB.Count == 1)
        {
            var a = filesA[0];
            var b = filesB[0];
            var name = a.FileName == b.FileName ? a.FileName : $"{a.FileName} ↔ {b.FileName}";
            pairs.Add(new FilePair(name, a.RelativePath, a.FullPath, b.RelativePath, b.FullPath, IsHeuristicRename: false));
            return pairs;
        }

        var mapB = new Dictionary<string, SourceBinaryFile>(StringComparer.OrdinalIgnoreCase);
        foreach (var b in filesB) mapB[b.RelativePath] = b;

        var unmatchedA = new List<SourceBinaryFile>();
        var matchedBKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        // Pass 1: Exact relative path match
        foreach (var a in filesA)
        {
            if (mapB.TryGetValue(a.RelativePath, out var b))
            {
                matchedBKeys.Add(b.RelativePath);
                pairs.Add(new FilePair(a.RelativePath, a.RelativePath, a.FullPath, b.RelativePath, b.FullPath, false));
            }
            else
            {
                unmatchedA.Add(a);
            }
        }

        var unmatchedB = filesB.Where(b => !matchedBKeys.Contains(b.RelativePath)).ToList();

        // Pass 2: Two-stage auxiliary Assembly Identity match for moved/renamed assemblies
        //   2a: Exact (Name, PublicKeyToken, Version) unique 1:1 pairing
        //   2b: Remaining unmatched (Name, PublicKeyToken) unique 1:1 pairing
        if (unmatchedA.Count > 0 && unmatchedB.Count > 0)
        {
            var idAGroups = unmatchedA
                .Select(a => (File: a, Id: ReadQuickAssemblyIdentity(a.FullPath)))
                .ToList();
            var idBGroups = unmatchedB
                .Select(b => (File: b, Id: ReadQuickAssemblyIdentity(b.FullPath)))
                .ToList();

            var pairedA = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var pairedB = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            // Pass 2a: exact (Name, Pkt, Version)
            var exactB = idBGroups
                .Where(x => x.Id is not null)
                .GroupBy(x => x.Id!.Value)
                .Where(g => g.Count() == 1)
                .ToDictionary(g => g.Key, g => g.First().File);
            var exactACounts = idAGroups
                .Where(x => x.Id is not null)
                .GroupBy(x => x.Id!.Value)
                .ToDictionary(g => g.Key, g => g.Count());

            foreach (var (a, id) in idAGroups)
            {
                if (id is not null && exactACounts[id.Value] == 1 && exactB.TryGetValue(id.Value, out var b) && pairedB.Add(b.RelativePath))
                {
                    pairedA.Add(a.RelativePath);
                    pairs.Add(new FilePair($"{id.Value.Name} ({a.RelativePath} → {b.RelativePath})",
                        a.RelativePath, a.FullPath, b.RelativePath, b.FullPath, IsHeuristicRename: true));
                }
            }

            // Pass 2b: remaining unmatched by (Name, Pkt)
            var remA = idAGroups.Where(x => !pairedA.Contains(x.File.RelativePath)).ToList();
            var remB = idBGroups.Where(x => !pairedB.Contains(x.File.RelativePath)).ToList();

            var softB = remB
                .Where(x => x.Id is not null)
                .GroupBy(x => (x.Id!.Value.Name, x.Id!.Value.Pkt))
                .Where(g => g.Count() == 1)
                .ToDictionary(g => g.Key, g => g.First().File);
            var softACounts = remA
                .Where(x => x.Id is not null)
                .GroupBy(x => (x.Id!.Value.Name, x.Id!.Value.Pkt))
                .ToDictionary(g => g.Key, g => g.Count());

            foreach (var (a, id) in remA)
            {
                if (id is not null)
                {
                    var key = (id.Value.Name, id.Value.Pkt);
                    if (softACounts[key] == 1 && softB.TryGetValue(key, out var b) && pairedB.Add(b.RelativePath))
                    {
                        pairedA.Add(a.RelativePath);
                        pairs.Add(new FilePair($"{id.Value.Name} ({a.RelativePath} → {b.RelativePath})",
                            a.RelativePath, a.FullPath, b.RelativePath, b.FullPath, IsHeuristicRename: true));
                        continue;
                    }
                }
                pairs.Add(new FilePair(a.RelativePath, a.RelativePath, a.FullPath, null, null, false));
            }

            foreach (var b in unmatchedB)
            {
                if (!pairedB.Contains(b.RelativePath))
                    pairs.Add(new FilePair(b.RelativePath, null, null, b.RelativePath, b.FullPath, false));
            }
        }
        else
        {
            foreach (var a in unmatchedA)
                pairs.Add(new FilePair(a.RelativePath, a.RelativePath, a.FullPath, null, null, false));
            foreach (var b in unmatchedB)
                pairs.Add(new FilePair(b.RelativePath, null, null, b.RelativePath, b.FullPath, false));
        }

        return pairs;
    }

    private static (string Name, string Pkt, string Version)? ReadQuickAssemblyIdentity(string path)
    {
        try
        {
            using var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            using var pe = new PEReader(fs, PEStreamOptions.Default);
            if (!pe.HasMetadata) return null;
            var mr = pe.GetMetadataReader();
            if (!mr.IsAssembly) return null;
            var ad = mr.GetAssemblyDefinition();
            var pk = ad.PublicKey.IsNil ? Array.Empty<byte>() : mr.GetBlobBytes(ad.PublicKey);
            return (mr.GetString(ad.Name), MetadataNameHelper.ComputePublicKeyToken(pk, true), ad.Version.ToString());
        }
        catch
        {
            return null;
        }
    }

    private async Task<AssemblyComparisonItem> ComparePairAsync(
        FilePair pair,
        ComparisonOptions options,
        string optionsHash,
        ConcurrentBag<ComparisonFailure> failures,
        Action onL1Hit,
        Action onL3Hit,
        CancellationToken ct)
    {
        // Added / Removed standalone assembly
        if (pair.FullPathA is null && pair.FullPathB is not null)
        {
            var diff = new DifferenceModel(
                MakeId(), DifferenceType.Added, pair.DisplayName,
                null, pair.RelativePathB, null, pair.FullPathB, null, null,
                null, null, null, ChangeCategory.Binary,
                $"Added assembly '{pair.RelativePathB}'", null, pair.RelativePathB,
                AnalysisConfidence.Exact, AnalysisStatus.Completed);
            return new AssemblyComparisonItem(pair.DisplayName, null, pair.RelativePathB, null, pair.FullPathB,
                DifferenceType.Added, ChangeCategory.Binary, AnalysisConfidence.Exact, AnalysisStatus.Completed,
                null, 1, 0, 0, 0, 0, [diff]);
        }

        if (pair.FullPathA is not null && pair.FullPathB is null)
        {
            var diff = new DifferenceModel(
                MakeId(), DifferenceType.Removed, pair.DisplayName,
                pair.RelativePathA, null, pair.FullPathA, null, null, null,
                null, null, null, ChangeCategory.Binary,
                $"Removed assembly '{pair.RelativePathA}'", pair.RelativePathA, null,
                AnalysisConfidence.Exact, AnalysisStatus.Completed);
            return new AssemblyComparisonItem(pair.DisplayName, pair.RelativePathA, null, pair.FullPathA, null,
                DifferenceType.Removed, ChangeCategory.Binary, AnalysisConfidence.Exact, AnalysisStatus.Completed,
                null, 0, 1, 0, 0, 0, [diff]);
        }

        string pathA = pair.FullPathA!;
        string pathB = pair.FullPathB!;

        // L2: Fast SHA-256 hash check (multi-module aware!)
        var hashA = await GetOrComputeFileHashAsync(pathA, options.UseCache, onL1Hit, ct).ConfigureAwait(false);
        var hashB = await GetOrComputeFileHashAsync(pathB, options.UseCache, onL1Hit, ct).ConfigureAwait(false);

        if (string.Equals(hashA, hashB, StringComparison.Ordinal))
        {
            // Verify whether main file declares linked .netmodules; if none, fast-path Exact Unchanged!
            var (hasNetModules, allPresentAndMatch) = VerifyMultiModuleFastPath(pathA, pathB);
            if (!hasNetModules || allPresentAndMatch)
            {
                return new AssemblyComparisonItem(
                    pair.DisplayName, pair.RelativePathA, pair.RelativePathB, pathA, pathB,
                    DifferenceType.Unchanged, ChangeCategory.Binary,
                    pair.IsHeuristicRename ? AnalysisConfidence.Heuristic : AnalysisConfidence.Exact,
                    AnalysisStatus.Completed, null, 0, 0, 0, 0, 0, Array.Empty<DifferenceModel>());
            }
        }

        // L3-L5: Load or compute full AssemblyModel (Metadata + Normalized IL + Resource SHA-256)
        var asmA = await LoadOrReadAssemblyAsync(pathA, hashA, options, optionsHash, onL3Hit, ct).ConfigureAwait(false);
        var asmB = await LoadOrReadAssemblyAsync(pathB, hashB, options, optionsHash, onL3Hit, ct).ConfigureAwait(false);

        // Handle non-managed native binaries gracefully
        if (asmA.LoadStatus == AssemblyLoadStatus.NativeOrNonManaged && asmB.LoadStatus == AssemblyLoadStatus.NativeOrNonManaged)
        {
            var diff = new DifferenceModel(
                MakeId(), DifferenceType.Modified, pair.DisplayName,
                pair.RelativePathA, pair.RelativePathB, pathA, pathB, null, null,
                null, null, null, ChangeCategory.Binary,
                "Non-managed native binary content differs (SHA-256 mismatch).",
                hashA[..12], hashB[..12], AnalysisConfidence.Exact, AnalysisStatus.Completed);
            return new AssemblyComparisonItem(pair.DisplayName, pair.RelativePathA, pair.RelativePathB, pathA, pathB,
                DifferenceType.Modified, ChangeCategory.Binary, AnalysisConfidence.Exact, AnalysisStatus.Completed,
                "Native PE binary comparison (binary hash only).", 0, 0, 1, 0, 0, [diff]);
        }

        // Handle corrupt / failed reads as isolated failures + Unknown
        if (asmA.LoadStatus is AssemblyLoadStatus.CorruptedPE or AssemblyLoadStatus.Failed ||
            asmB.LoadStatus is AssemblyLoadStatus.CorruptedPE or AssemblyLoadStatus.Failed)
        {
            if (asmA.LoadStatus is AssemblyLoadStatus.CorruptedPE or AssemblyLoadStatus.Failed)
                failures.Add(new ComparisonFailure("A", pair.RelativePathA ?? pair.DisplayName, pathA, asmA.LoadStatus.ToString(), asmA.DiagnosticMessage ?? "Read failed", true));
            if (asmB.LoadStatus is AssemblyLoadStatus.CorruptedPE or AssemblyLoadStatus.Failed)
                failures.Add(new ComparisonFailure("B", pair.RelativePathB ?? pair.DisplayName, pathB, asmB.LoadStatus.ToString(), asmB.DiagnosticMessage ?? "Read failed", true));

            var diag = $"A: {asmA.LoadStatus} ({asmA.DiagnosticMessage ?? "OK"}); B: {asmB.LoadStatus} ({asmB.DiagnosticMessage ?? "OK"})";
            var diff = new DifferenceModel(MakeId(), DifferenceType.Unknown, pair.DisplayName,
                pair.RelativePathA, pair.RelativePathB, pathA, pathB, null, null,
                null, null, null, ChangeCategory.Binary, diag, null, null, AnalysisConfidence.Unknown, AnalysisStatus.Failed);
            return new AssemblyComparisonItem(pair.DisplayName, pair.RelativePathA, pair.RelativePathB, pathA, pathB,
                DifferenceType.Unknown, ChangeCategory.Binary, AnalysisConfidence.Unknown, AnalysisStatus.Failed,
                diag, 0, 0, 0, 0, 1, [diff]);
        }

        // Multi-module composite hash fast check (if main matched or differed)
        if (asmA.HasMissingModules || asmB.HasMissingModules)
        {
            var diag = $"Missing linked .netmodule detected (A missing={asmA.HasMissingModules}, B missing={asmB.HasMissingModules}).";
            var diff = new DifferenceModel(MakeId(), DifferenceType.Unknown, asmA.Name,
                pair.RelativePathA, pair.RelativePathB, pathA, pathB, null, null,
                null, null, null, ChangeCategory.Metadata, diag, null, null, AnalysisConfidence.Unknown, AnalysisStatus.Unknown);
            return new AssemblyComparisonItem(asmA.Name, pair.RelativePathA, pair.RelativePathB, pathA, pathB,
                DifferenceType.Unknown, ChangeCategory.Metadata, AnalysisConfidence.Unknown, AnalysisStatus.Unknown,
                diag, 0, 0, 0, 0, 1, [diff]);
        }

        if (asmA.CompositeAssemblyHash is not null && asmA.CompositeAssemblyHash == asmB.CompositeAssemblyHash)
        {
            return new AssemblyComparisonItem(asmA.Name, pair.RelativePathA, pair.RelativePathB, pathA, pathB,
                DifferenceType.Unchanged, ChangeCategory.Binary, AnalysisConfidence.Exact, AnalysisStatus.Completed,
                null, 0, 0, 0, 0, 0, Array.Empty<DifferenceModel>());
        }

        // Full semantic comparison: Metadata, References, Resources, Types, Members, Normalized IL
        var diffs = CompareAssemblyModels(asmA, asmB, pair);

        int added = diffs.Count(d => d.DifferenceType == DifferenceType.Added);
        int removed = diffs.Count(d => d.DifferenceType == DifferenceType.Removed);
        int modified = diffs.Count(d => d.DifferenceType == DifferenceType.Modified && d.ChangeCategory != ChangeCategory.CompilationNoise);
        int unknown = diffs.Count(d => d.DifferenceType == DifferenceType.Unknown);

        if (diffs.Count == 0)
        {
            // Binary hash differed, yet 0 semantic Metadata/Resource/Reference/IL diffs => CompilationNoise!
            var noiseDiff = new DifferenceModel(
                MakeId(), DifferenceType.Modified, asmA.Name,
                pair.RelativePathA, pair.RelativePathB, pathA, pathB, null, null,
                null, null, null, ChangeCategory.CompilationNoise,
                $"Binary changed without semantic code/metadata differences (MVID: {asmA.Mvid} → {asmB.Mvid}).",
                asmA.Mvid.ToString(), asmB.Mvid.ToString(), AnalysisConfidence.Normalized, AnalysisStatus.Completed);

            return new AssemblyComparisonItem(
                asmA.Name, pair.RelativePathA, pair.RelativePathB, pathA, pathB,
                DifferenceType.Modified, ChangeCategory.CompilationNoise, AnalysisConfidence.Normalized, AnalysisStatus.Completed,
                "Pure compilation noise (MVID/timestamp/PDB only).",
                0, 0, 0, 1, 0,
                options.IncludeCompilationNoise ? [noiseDiff] : Array.Empty<DifferenceModel>());
        }

        var overall = unknown > 0 ? DifferenceType.Unknown : DifferenceType.Modified;
        var primaryCat = diffs.Any(d => d.ChangeCategory == ChangeCategory.IL) ? ChangeCategory.IL
            : diffs.Any(d => d.ChangeCategory == ChangeCategory.Signature) ? ChangeCategory.Signature
            : diffs.Any(d => d.ChangeCategory == ChangeCategory.Resource) ? ChangeCategory.Resource
            : diffs.First().ChangeCategory;
        var overallConf = unknown > 0 ? AnalysisConfidence.Unknown
            : pair.IsHeuristicRename || diffs.Any(d => d.Confidence == AnalysisConfidence.Heuristic) ? AnalysisConfidence.Heuristic
            : AnalysisConfidence.Normalized;

        return new AssemblyComparisonItem(
            asmA.Name, pair.RelativePathA, pair.RelativePathB, pathA, pathB,
            overall, primaryCat, overallConf,
            unknown > 0 ? AnalysisStatus.Unknown : AnalysisStatus.Completed,
            null, added, removed, modified, 0, unknown, diffs);
    }

    private static List<DifferenceModel> CompareAssemblyModels(AssemblyModel a, AssemblyModel b, FilePair pair)
    {
        var diffs = new List<DifferenceModel>();
        string asmName = a.Name;

        // 1. Assembly Identity (Version / Culture / PublicKeyToken)
        if (a.Version != b.Version || a.PublicKeyToken != b.PublicKeyToken || a.Culture != b.Culture)
        {
            diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, null, null, null, null, null, null, null,
                ChangeCategory.Metadata, "Assembly identity changed", a.FullName, b.FullName, AnalysisConfidence.Exact));
        }

        // 2. Assembly Custom Attributes (ignoring purely informational/debuggable noise? Keep exact attribute diffs!)
        CompareAttributes(diffs, asmName, pair, null, null, a.FilePath, b.FilePath, null, null, a.CustomAttributes, b.CustomAttributes);

        // 3. Assembly References (group by FullName first to handle duplicate Name with different versions safely)
        var refsA = BuildUniqueMap(a.AssemblyReferences, r => r.FullName, StringComparer.OrdinalIgnoreCase,
            out var dupRefsA);
        var refsB = BuildUniqueMap(b.AssemblyReferences, r => r.FullName, StringComparer.OrdinalIgnoreCase,
            out var dupRefsB);
        foreach (var dup in dupRefsA.Union(dupRefsB, StringComparer.OrdinalIgnoreCase))
        {
            diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, a.FilePath, b.FilePath, null, null, null, dup, null,
                ChangeCategory.Reference, $"Duplicate assembly reference '{dup}' detected; exact pairing is ambiguous.",
                dupRefsA.Contains(dup) ? "duplicate" : null, dupRefsB.Contains(dup) ? "duplicate" : null, AnalysisConfidence.Unknown));
        }
        foreach (var (fullName, ra) in refsA)
        {
            if (!refsB.ContainsKey(fullName))
                diffs.Add(MakeDiff(DifferenceType.Removed, asmName, pair, a.FilePath, b.FilePath, null, null, null, ra.Name, null,
                    ChangeCategory.Reference, $"Removed assembly reference '{ra.FullName}'", ra.FullName, null, AnalysisConfidence.Exact));
        }
        foreach (var (fullName, rb) in refsB)
        {
            if (!refsA.ContainsKey(fullName))
                diffs.Add(MakeDiff(DifferenceType.Added, asmName, pair, a.FilePath, b.FilePath, null, null, null, rb.Name, null,
                    ChangeCategory.Reference, $"Added assembly reference '{rb.FullName}'", null, rb.FullName, AnalysisConfidence.Exact));
        }

        // 4. Resources (Name + Type + Length + Content SHA-256!)
        var resA = BuildUniqueMap(a.Resources, r => r.Name, StringComparer.Ordinal, out var dupResA);
        var resB = BuildUniqueMap(b.Resources, r => r.Name, StringComparer.Ordinal, out var dupResB);
        foreach (var dup in dupResA.Union(dupResB, StringComparer.Ordinal))
        {
            diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, a.FilePath, b.FilePath, null, null, null, dup, null,
                ChangeCategory.Resource, $"Duplicate resource name '{dup}' detected; cannot compare deterministically.",
                dupResA.Contains(dup) ? "duplicate" : null, dupResB.Contains(dup) ? "duplicate" : null, AnalysisConfidence.Unknown));
        }
        foreach (var (rName, ra) in resA)
        {
            if (!resB.TryGetValue(rName, out var rb))
            {
                diffs.Add(MakeDiff(DifferenceType.Removed, asmName, pair, a.FilePath, b.FilePath, null, null, null, rName, null,
                    ChangeCategory.Resource, $"Removed resource '{rName}' ({ra.Length} B)", $"{ra.ResourceType}:{ra.Length}:{ra.ContentSha256}", null, AnalysisConfidence.Exact));
            }
            else if (ra.Confidence == AnalysisConfidence.Unknown || rb.Confidence == AnalysisConfidence.Unknown)
            {
                diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, a.FilePath, b.FilePath, null, null, null, rName, null,
                    ChangeCategory.Resource, $"Resource '{rName}' content could not be verified ({ra.DiagnosticMessage ?? rb.DiagnosticMessage})",
                    ra.ContentSha256, rb.ContentSha256, AnalysisConfidence.Unknown));
            }
            else if (ra.ResourceType != rb.ResourceType || ra.Length != rb.Length || ra.ContentSha256 != rb.ContentSha256)
            {
                diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.FilePath, b.FilePath, null, null, null, rName, null,
                    ChangeCategory.Resource, $"Resource '{rName}' content or metadata changed",
                    $"{ra.ResourceType} {ra.Length}B sha256:{ShortHash(ra.ContentSha256)}",
                    $"{rb.ResourceType} {rb.Length}B sha256:{ShortHash(rb.ContentSha256)}",
                    AnalysisConfidence.Exact));
            }
        }
        foreach (var (rName, rb) in resB)
        {
            if (!resA.ContainsKey(rName))
                diffs.Add(MakeDiff(DifferenceType.Added, asmName, pair, a.FilePath, b.FilePath, null, null, null, rName, null,
                    ChangeCategory.Resource, $"Added resource '{rName}' ({rb.Length} B)", null, $"{rb.ResourceType}:{rb.Length}:{ShortHash(rb.ContentSha256)}", AnalysisConfidence.Exact));
        }

        // 5. Types (flatten nested types, skip Level-1 attributed state machines whose bodies are already folded into their source methods!)
        var typesA = BuildUniqueMap(FlattenTypes(a.AllTypes), t => t.FullName, StringComparer.Ordinal, out var dupTypesA);
        var typesB = BuildUniqueMap(FlattenTypes(b.AllTypes), t => t.FullName, StringComparer.Ordinal, out var dupTypesB);
        foreach (var dup in dupTypesA.Union(dupTypesB, StringComparer.Ordinal))
        {
            diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, a.FilePath, b.FilePath, null, null, dup, null, null,
                ChangeCategory.Metadata, $"Duplicate type full name '{dup}' detected across modules or obfuscation; marked Unknown.",
                dupTypesA.Contains(dup) ? "duplicate" : null, dupTypesB.Contains(dup) ? "duplicate" : null, AnalysisConfidence.Unknown));
        }

        foreach (var (tName, ta) in typesA)
        {
            if (IsFoldedStateMachineType(ta)) continue;
            if (!typesB.TryGetValue(tName, out var tb))
            {
                diffs.Add(MakeDiff(DifferenceType.Removed, asmName, pair, ta.ModuleFilePath, null, ta.MetadataToken, null, tName, null, null,
                    ChangeCategory.Metadata, $"Removed {ta.TypeKind} '{tName}'", tName, null, AnalysisConfidence.Exact));
                continue;
            }

            CompareTypeModels(diffs, asmName, pair, ta, tb);
        }

        foreach (var (tName, tb) in typesB)
        {
            if (IsFoldedStateMachineType(tb)) continue;
            if (!typesA.ContainsKey(tName))
            {
                diffs.Add(MakeDiff(DifferenceType.Added, asmName, pair, null, tb.ModuleFilePath, null, tb.MetadataToken, tName, null, null,
                    ChangeCategory.Metadata, $"Added {tb.TypeKind} '{tName}'", null, tName, AnalysisConfidence.Exact));
            }
        }

        return diffs;
    }

    private static bool IsFoldedStateMachineType(TypeModel t)
        => t.IsCompilerGenerated && t.Methods.Count > 0 && t.Methods.All(m => m.LogicalOwnerKey is not null || !m.HasMethodBody);

    private static IEnumerable<TypeModel> FlattenTypes(IEnumerable<TypeModel> types)
    {
        foreach (var t in types)
        {
            yield return t;
            foreach (var n in FlattenTypes(t.NestedTypes))
                yield return n;
        }
    }

    private static void CompareTypeModels(List<DifferenceModel> diffs, string asmName, FilePair pair, TypeModel a, TypeModel b)
    {
        // Type-level metadata
        if (a.TypeKind != b.TypeKind || a.Visibility != b.Visibility || a.RawTypeAttributes != b.RawTypeAttributes || a.BaseType != b.BaseType)
        {
            diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, a.MetadataToken, b.MetadataToken,
                a.FullName, null, null, ChangeCategory.Metadata,
                $"Type declaration changed on '{a.FullName}'",
                $"{a.Visibility} {a.TypeKind} (0x{a.RawTypeAttributes:X}) : {a.BaseType}",
                $"{b.Visibility} {b.TypeKind} (0x{b.RawTypeAttributes:X}) : {b.BaseType}",
                AnalysisConfidence.Exact));
        }

        if (!a.Interfaces.SequenceEqual(b.Interfaces, StringComparer.Ordinal))
        {
            diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, a.MetadataToken, b.MetadataToken,
                a.FullName, null, null, ChangeCategory.Metadata,
                $"Implemented interfaces changed on '{a.FullName}'",
                string.Join(", ", a.Interfaces), string.Join(", ", b.Interfaces), AnalysisConfidence.Exact));
        }

        var gpA = FormatGenericParams(a.GenericParameters);
        var gpB = FormatGenericParams(b.GenericParameters);
        if (gpA != gpB)
        {
            diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, a.MetadataToken, b.MetadataToken,
                a.FullName, null, null, ChangeCategory.Signature,
                $"Generic parameters or constraints changed on '{a.FullName}'", gpA, gpB, AnalysisConfidence.Exact));
        }

        CompareAttributes(diffs, asmName, pair, a.FullName, null, a.ModuleFilePath, b.ModuleFilePath, a.MetadataToken, b.MetadataToken, a.Attributes, b.Attributes);

        // Fields
        CompareFields(diffs, asmName, pair, a, b);

        // Properties
        CompareProperties(diffs, asmName, pair, a, b);

        // Events
        CompareEvents(diffs, asmName, pair, a, b);

        // Methods (4-step deterministic pairing + Normalized IL)
        CompareMethods(diffs, asmName, pair, a, b);
    }

    private static Dictionary<string, T> BuildUniqueMap<T>(
        IEnumerable<T> items,
        Func<T, string> keySelector,
        StringComparer comparer,
        out HashSet<string> duplicateKeys)
    {
        var map = new Dictionary<string, T>(comparer);
        duplicateKeys = new HashSet<string>(comparer);
        foreach (var item in items)
        {
            var key = keySelector(item);
            if (duplicateKeys.Contains(key)) continue;
            if (!map.TryAdd(key, item))
            {
                map.Remove(key);
                duplicateKeys.Add(key);
            }
        }
        return map;
    }

    private static void CompareFields(List<DifferenceModel> diffs, string asmName, FilePair pair, TypeModel a, TypeModel b)
    {
        var mapA = BuildUniqueMap(a.Fields, f => f.Name, StringComparer.Ordinal, out var dupA);
        var mapB = BuildUniqueMap(b.Fields, f => f.Name, StringComparer.Ordinal, out var dupB);
        foreach (var dup in dupA.Union(dupB, StringComparer.Ordinal))
        {
            diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, null, null,
                a.FullName, dup, null, ChangeCategory.Metadata, $"Duplicate field name '{dup}' on '{a.FullName}'; marked Unknown.",
                dupA.Contains(dup) ? "duplicate" : null, dupB.Contains(dup) ? "duplicate" : null, AnalysisConfidence.Unknown));
        }

        foreach (var (name, fa) in mapA)
        {
            if (!mapB.TryGetValue(name, out var fb))
            {
                diffs.Add(MakeDiff(DifferenceType.Removed, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, fa.MetadataToken, null,
                    a.FullName, name, null, ChangeCategory.Metadata, $"Removed field '{name}' ({fa.FieldType})", fa.FieldType, null, AnalysisConfidence.Exact));
                continue;
            }
            if (fa.FieldType != fb.FieldType || fa.RawFieldAttributes != fb.RawFieldAttributes || fa.ConstantValue != fb.ConstantValue)
            {
                diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, fa.MetadataToken, fb.MetadataToken,
                    a.FullName, name, null, ChangeCategory.Metadata, $"Field '{name}' definition/value changed",
                    $"{fa.Visibility} {fa.FieldType} (0x{fa.RawFieldAttributes:X}) = {fa.ConstantValue ?? "<none>"}",
                    $"{fb.Visibility} {fb.FieldType} (0x{fb.RawFieldAttributes:X}) = {fb.ConstantValue ?? "<none>"}",
                    AnalysisConfidence.Exact));
            }
            CompareAttributes(diffs, asmName, pair, a.FullName, name, a.ModuleFilePath, b.ModuleFilePath, fa.MetadataToken, fb.MetadataToken, fa.Attributes, fb.Attributes);
        }
        foreach (var (name, fb) in mapB)
        {
            if (!mapA.ContainsKey(name))
                diffs.Add(MakeDiff(DifferenceType.Added, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, null, fb.MetadataToken,
                    a.FullName, name, null, ChangeCategory.Metadata, $"Added field '{name}' ({fb.FieldType})", null, fb.FieldType, AnalysisConfidence.Exact));
        }
    }

    private static void CompareProperties(List<DifferenceModel> diffs, string asmName, FilePair pair, TypeModel a, TypeModel b)
    {
        static string PropKey(PropertyModel p) => $"{p.Name}[{string.Join(",", p.IndexerParameterTypes)}]";
        var mapA = BuildUniqueMap(a.Properties, PropKey, StringComparer.Ordinal, out var dupA);
        var mapB = BuildUniqueMap(b.Properties, PropKey, StringComparer.Ordinal, out var dupB);
        foreach (var dup in dupA.Union(dupB, StringComparer.Ordinal))
        {
            diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, null, null,
                a.FullName, dup, null, ChangeCategory.Signature, $"Duplicate property key '{dup}' on '{a.FullName}'; marked Unknown.",
                dupA.Contains(dup) ? "duplicate" : null, dupB.Contains(dup) ? "duplicate" : null, AnalysisConfidence.Unknown));
        }

        foreach (var (key, pa) in mapA)
        {
            if (!mapB.TryGetValue(key, out var pb))
            {
                diffs.Add(MakeDiff(DifferenceType.Removed, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, pa.MetadataToken, null,
                    a.FullName, pa.Name, null, ChangeCategory.Signature, $"Removed property '{pa.Name}'", pa.PropertyType, null, AnalysisConfidence.Exact));
                continue;
            }
            if (pa.PropertyType != pb.PropertyType || pa.RawPropertyAttributes != pb.RawPropertyAttributes ||
                (pa.GetterMethodKey is not null) != (pb.GetterMethodKey is not null) ||
                (pa.SetterMethodKey is not null) != (pb.SetterMethodKey is not null))
            {
                diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, pa.MetadataToken, pb.MetadataToken,
                    a.FullName, pa.Name, null, ChangeCategory.Signature, $"Property '{pa.Name}' signature/accessors changed",
                    $"{pa.PropertyType} get={pa.GetterMethodKey != null} set={pa.SetterMethodKey != null}",
                    $"{pb.PropertyType} get={pb.GetterMethodKey != null} set={pb.SetterMethodKey != null}",
                    AnalysisConfidence.Exact));
            }
            CompareAttributes(diffs, asmName, pair, a.FullName, pa.Name, a.ModuleFilePath, b.ModuleFilePath, pa.MetadataToken, pb.MetadataToken, pa.Attributes, pb.Attributes);
        }
        foreach (var (key, pb) in mapB)
        {
            if (!mapA.ContainsKey(key))
                diffs.Add(MakeDiff(DifferenceType.Added, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, null, pb.MetadataToken,
                    a.FullName, pb.Name, null, ChangeCategory.Signature, $"Added property '{pb.Name}'", null, pb.PropertyType, AnalysisConfidence.Exact));
        }
    }

    private static void CompareEvents(List<DifferenceModel> diffs, string asmName, FilePair pair, TypeModel a, TypeModel b)
    {
        var mapA = BuildUniqueMap(a.Events, e => e.Name, StringComparer.Ordinal, out var dupA);
        var mapB = BuildUniqueMap(b.Events, e => e.Name, StringComparer.Ordinal, out var dupB);
        foreach (var dup in dupA.Union(dupB, StringComparer.Ordinal))
        {
            diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, null, null,
                a.FullName, dup, null, ChangeCategory.Signature, $"Duplicate event name '{dup}' on '{a.FullName}'; marked Unknown.",
                dupA.Contains(dup) ? "duplicate" : null, dupB.Contains(dup) ? "duplicate" : null, AnalysisConfidence.Unknown));
        }
        foreach (var (name, ea) in mapA)
        {
            if (!mapB.TryGetValue(name, out var eb))
            {
                diffs.Add(MakeDiff(DifferenceType.Removed, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, ea.MetadataToken, null,
                    a.FullName, name, null, ChangeCategory.Signature, $"Removed event '{name}'", ea.EventHandlerType, null, AnalysisConfidence.Exact));
                continue;
            }
            if (ea.EventHandlerType != eb.EventHandlerType || ea.RawEventAttributes != eb.RawEventAttributes)
            {
                diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, ea.MetadataToken, eb.MetadataToken,
                    a.FullName, name, null, ChangeCategory.Signature, $"Event '{name}' handler type changed",
                    ea.EventHandlerType, eb.EventHandlerType, AnalysisConfidence.Exact));
            }
            CompareAttributes(diffs, asmName, pair, a.FullName, name, a.ModuleFilePath, b.ModuleFilePath, ea.MetadataToken, eb.MetadataToken, ea.Attributes, eb.Attributes);
        }
        foreach (var (name, eb) in mapB)
        {
            if (!mapA.ContainsKey(name))
                diffs.Add(MakeDiff(DifferenceType.Added, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, null, eb.MetadataToken,
                    a.FullName, name, null, ChangeCategory.Signature, $"Added event '{name}'", null, eb.EventHandlerType, AnalysisConfidence.Exact));
        }
    }

    /// <summary>
    /// 4-step deterministic method pairing per ClaudePlan.md §7.8:
    ///   1. Exact signature match (DeclaringType + Name + GenericArity + ParamTypes + ReturnType)
    ///   2. Single unmatched method with same Name on both sides -> Signature Modified (Heuristic)
    ///   3. Multiple overloads with same Name -> match ONLY when NormalizedILHash is unique 1-to-1 (Heuristic)
    ///   4. Remaining -> report Removed & Added without guessing
    /// </summary>
    private static void CompareMethods(List<DifferenceModel> diffs, string asmName, FilePair pair, TypeModel a, TypeModel b)
    {
        var mapB = BuildUniqueMap(b.Methods, m => m.SignatureKey, StringComparer.Ordinal, out var dupSigB);
        var mapAUnique = BuildUniqueMap(a.Methods, m => m.SignatureKey, StringComparer.Ordinal, out var dupSigA);
        foreach (var dup in dupSigA.Union(dupSigB, StringComparer.Ordinal))
        {
            diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, a.ModuleFilePath, b.ModuleFilePath, null, null,
                a.FullName, dup, dup, ChangeCategory.Signature, $"Duplicate method signature '{dup}' on '{a.FullName}'; marked Unknown.",
                dupSigA.Contains(dup) ? "duplicate" : null, dupSigB.Contains(dup) ? "duplicate" : null, AnalysisConfidence.Unknown));
        }

        var unmatchedA = new List<MethodModel>();
        var matchedBKeys = new HashSet<string>(StringComparer.Ordinal);

        // Step 1: Exact signature pairing
        foreach (var ma in mapAUnique.Values)
        {
            if (mapB.TryGetValue(ma.SignatureKey, out var mb))
            {
                matchedBKeys.Add(mb.SignatureKey);
                ComparePairedMethod(diffs, asmName, pair, a, b, ma, mb, isHeuristicPair: false);
            }
            else
            {
                unmatchedA.Add(ma);
            }
        }

        var unmatchedB = mapB.Values.Where(m => !matchedBKeys.Contains(m.SignatureKey)).ToList();
        if (unmatchedA.Count == 0 && unmatchedB.Count == 0) return;

        // Group remaining unmatched methods by Name
        var groupA = unmatchedA.GroupBy(m => m.Name, StringComparer.Ordinal).ToDictionary(g => g.Key, g => g.ToList(), StringComparer.Ordinal);
        var groupB = unmatchedB.GroupBy(m => m.Name, StringComparer.Ordinal).ToDictionary(g => g.Key, g => g.ToList(), StringComparer.Ordinal);
        var allNames = groupA.Keys.Union(groupB.Keys, StringComparer.Ordinal);

        foreach (var name in allNames)
        {
            groupA.TryGetValue(name, out var listA);
            groupB.TryGetValue(name, out var listB);
            listA ??= new List<MethodModel>();
            listB ??= new List<MethodModel>();

            // Step 2: Single remaining candidate on both sides -> Signature Modified (Heuristic)
            if (listA.Count == 1 && listB.Count == 1)
            {
                diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.ModuleFilePath, b.ModuleFilePath,
                    listA[0].MetadataToken, listB[0].MetadataToken, a.FullName, name, listB[0].SignatureKey,
                    ChangeCategory.Signature, $"Method signature modified for '{name}' (heuristic match)",
                    listA[0].SignatureKey, listB[0].SignatureKey, AnalysisConfidence.Heuristic));
                ComparePairedMethod(diffs, asmName, pair, a, b, listA[0], listB[0], isHeuristicPair: true);
                continue;
            }

            // Step 3: Multiple overloads -> unique 1-to-1 NormalizedILHash match only
            var pairedBIdx = new HashSet<int>();
            var pairedAIdx = new HashSet<int>();
            if (listA.Count > 0 && listB.Count > 0)
            {
                var hashCountsA = listA.Where(m => m.NormalizedILHash is not null).GroupBy(m => m.NormalizedILHash!).ToDictionary(g => g.Key, g => g.Count());
                var hashCountsB = listB.Where(m => m.NormalizedILHash is not null).GroupBy(m => m.NormalizedILHash!).ToDictionary(g => g.Key, g => g.Count());

                for (int ia = 0; ia < listA.Count; ia++)
                {
                    var h = listA[ia].NormalizedILHash;
                    if (h is null || hashCountsA.GetValueOrDefault(h) != 1 || hashCountsB.GetValueOrDefault(h) != 1) continue;
                    int ib = listB.FindIndex(m => m.NormalizedILHash == h);
                    if (ib >= 0 && pairedBIdx.Add(ib))
                    {
                        pairedAIdx.Add(ia);
                        diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, a.ModuleFilePath, b.ModuleFilePath,
                            listA[ia].MetadataToken, listB[ib].MetadataToken, a.FullName, name, listB[ib].SignatureKey,
                            ChangeCategory.Signature, $"Overload signature modified for '{name}' (unique IL fingerprint match)",
                            listA[ia].SignatureKey, listB[ib].SignatureKey, AnalysisConfidence.Heuristic));
                        ComparePairedMethod(diffs, asmName, pair, a, b, listA[ia], listB[ib], isHeuristicPair: true);
                    }
                }
            }

            // Step 4: Remaining unmatched -> Removed / Added (do not guess)
            for (int ia = 0; ia < listA.Count; ia++)
            {
                if (pairedAIdx.Contains(ia)) continue;
                var ma = listA[ia];
                diffs.Add(MakeDiff(DifferenceType.Removed, asmName, pair, a.ModuleFilePath, b.ModuleFilePath,
                    ma.MetadataToken, null, a.FullName, ma.Name, ma.SignatureKey,
                    ChangeCategory.Signature, $"Removed method '{ma.Name}'", ma.SignatureKey, null, AnalysisConfidence.Exact));
            }
            for (int ib = 0; ib < listB.Count; ib++)
            {
                if (pairedBIdx.Contains(ib)) continue;
                var mb = listB[ib];
                diffs.Add(MakeDiff(DifferenceType.Added, asmName, pair, a.ModuleFilePath, b.ModuleFilePath,
                    null, mb.MetadataToken, a.FullName, mb.Name, mb.SignatureKey,
                    ChangeCategory.Signature, $"Added method '{mb.Name}'", null, mb.SignatureKey, AnalysisConfidence.Exact));
            }
        }
    }

    private static void ComparePairedMethod(
        List<DifferenceModel> diffs, string asmName, FilePair pair, TypeModel typeA, TypeModel typeB,
        MethodModel a, MethodModel b, bool isHeuristicPair)
    {
        var baseConf = isHeuristicPair ? AnalysisConfidence.Heuristic : AnalysisConfidence.Exact;

        // Method flags / PInvoke / Generic constraints / Parameter defaults
        if (a.RawMethodAttributes != b.RawMethodAttributes || a.RawImplAttributes != b.RawImplAttributes || a.PInvokeInfo != b.PInvokeInfo)
        {
            diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, typeA.ModuleFilePath, typeB.ModuleFilePath,
                a.MetadataToken, b.MetadataToken, typeA.FullName, a.Name, a.SignatureKey, ChangeCategory.Metadata,
                $"Method flags or P/Invoke changed on '{a.Name}'",
                $"Attr=0x{a.RawMethodAttributes:X} Impl=0x{a.RawImplAttributes:X} PInvoke={a.PInvokeInfo}",
                $"Attr=0x{b.RawMethodAttributes:X} Impl=0x{b.RawImplAttributes:X} PInvoke={b.PInvokeInfo}",
                baseConf));
        }

        var pDefA = string.Join(";", a.Parameters.Select(p => $"{p.SequenceNumber}:{p.Attributes}:{p.DefaultValue ?? ""}"));
        var pDefB = string.Join(";", b.Parameters.Select(p => $"{p.SequenceNumber}:{p.Attributes}:{p.DefaultValue ?? ""}"));
        if (pDefA != pDefB)
        {
            diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, typeA.ModuleFilePath, typeB.ModuleFilePath,
                a.MetadataToken, b.MetadataToken, typeA.FullName, a.Name, a.SignatureKey, ChangeCategory.Metadata,
                $"Parameter attributes or default values changed on '{a.Name}'", pDefA, pDefB, baseConf));
        }

        var gpA = FormatGenericParams(a.GenericParameters);
        var gpB = FormatGenericParams(b.GenericParameters);
        if (gpA != gpB)
        {
            diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, typeA.ModuleFilePath, typeB.ModuleFilePath,
                a.MetadataToken, b.MetadataToken, typeA.FullName, a.Name, a.SignatureKey, ChangeCategory.Signature,
                $"Method generic constraints changed on '{a.Name}'", gpA, gpB, baseConf));
        }

        CompareAttributes(diffs, asmName, pair, typeA.FullName, a.Name, typeA.ModuleFilePath, typeB.ModuleFilePath,
            a.MetadataToken, b.MetadataToken, a.Attributes, b.Attributes);

        // Normalized IL body comparison
        if (a.BodyConfidence == AnalysisConfidence.Unknown || b.BodyConfidence == AnalysisConfidence.Unknown)
        {
            diffs.Add(MakeDiff(DifferenceType.Unknown, asmName, pair, typeA.ModuleFilePath, typeB.ModuleFilePath,
                a.MetadataToken, b.MetadataToken, typeA.FullName, a.Name, a.SignatureKey, ChangeCategory.IL,
                $"Method body could not be reliably normalized ({a.BodyDiagnostic ?? b.BodyDiagnostic})",
                a.NormalizedILHash, b.NormalizedILHash, AnalysisConfidence.Unknown));
        }
        else if (a.HasMethodBody != b.HasMethodBody || a.NormalizedILHash != b.NormalizedILHash)
        {
            diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, typeA.ModuleFilePath, typeB.ModuleFilePath,
                a.MetadataToken, b.MetadataToken, typeA.FullName, a.Name, a.SignatureKey, ChangeCategory.IL,
                $"Method IL body changed in '{typeA.FullName}.{a.Name}'",
                ShortHash(a.NormalizedILHash), ShortHash(b.NormalizedILHash),
                isHeuristicPair ? AnalysisConfidence.Heuristic : AnalysisConfidence.Normalized));
        }
    }

    private static void CompareAttributes(
        List<DifferenceModel> diffs, string asmName, FilePair pair, string? typeFullName, string? memberName,
        string? modA, string? modB, int? tokA, int? tokB,
        IReadOnlyList<CustomAttributeModel> attrsA, IReadOnlyList<CustomAttributeModel> attrsB)
    {
        // Ignore pure compiler-emitted diagnostic attributes that only carry build timestamps/debug flags?
        // Plan §7.8: preserve metadata differences; only skip DebuggableAttribute if desired? No, keep ALL custom attributes exact!
        var setA = attrsA.Select(a => $"{a.AttributeType}::{a.RawValueHash}").ToHashSet(StringComparer.Ordinal);
        var setB = attrsB.Select(b => $"{b.AttributeType}::{b.RawValueHash}").ToHashSet(StringComparer.Ordinal);
        if (setA.SetEquals(setB)) return;

        var removed = attrsA.Where(x => !setB.Contains($"{x.AttributeType}::{x.RawValueHash}")).Select(x => x.AttributeType).Distinct().ToList();
        var added = attrsB.Where(x => !setA.Contains($"{x.AttributeType}::{x.RawValueHash}")).Select(x => x.AttributeType).Distinct().ToList();

        diffs.Add(MakeDiff(DifferenceType.Modified, asmName, pair, modA, modB, tokA, tokB,
            typeFullName, memberName, null, ChangeCategory.Attribute,
            $"Custom attributes changed on '{memberName ?? typeFullName ?? asmName}'",
            removed.Count > 0 ? string.Join(", ", removed) : "<none>",
            added.Count > 0 ? string.Join(", ", added) : "<none>",
            AnalysisConfidence.Exact));
    }

    private async Task<string> GetOrComputeFileHashAsync(string path, bool useCache, Action onHit, CancellationToken ct)
    {
        var fi = new FileInfo(path);
        if (useCache && _cacheStore is not null)
        {
            var cached = await _cacheStore.TryGetFileHashAsync(path, fi.Length, fi.LastWriteTimeUtc.Ticks, ct).ConfigureAwait(false);
            if (cached is not null)
            {
                onHit();
                return cached;
            }
        }

        string hash;
        await using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 81920, useAsync: true))
        {
            var bytes = await SHA256.HashDataAsync(fs, ct).ConfigureAwait(false);
            hash = Convert.ToHexString(bytes);
        }

        if (useCache && _cacheStore is not null)
        {
            try { await _cacheStore.SaveFileHashAsync(path, fi.Length, fi.LastWriteTimeUtc.Ticks, hash, ct).ConfigureAwait(false); }
            catch { /* Cache write failure never blocks comparison */ }
        }
        return hash;
    }

    private async Task<AssemblyModel> LoadOrReadAssemblyAsync(
        string path, string fileHash, ComparisonOptions options, string optionsHash, Action onL3Hit, CancellationToken ct)
    {
        if (options.UseCache && _cacheStore is not null)
        {
            var cached = await _cacheStore.TryGetAssemblyAsync(fileHash, VersionInfo.EngineVersion, VersionInfo.AnalysisVersion, optionsHash, ct).ConfigureAwait(false);
            if (cached is not null && !cached.HasMissingModules)
            {
                onL3Hit();
                // Rebind local file path in case same file hash lives at a different path
                return cached with { FilePath = path };
            }
        }

        var readOpts = new AssemblyReadOptions
        {
            ComputeNormalizedIL = true,
            ComputeResourceHashes = true,
            AdditionalSearchPaths = options.AdditionalSearchPaths
        };
        var model = await _metadataReader.ReadAssemblyAsync(path, readOpts, ct).ConfigureAwait(false);

        if (options.UseCache && _cacheStore is not null &&
            model.LoadStatus == AssemblyLoadStatus.Succeeded &&
            model.Snapshot?.IntegrityVerified == true)
        {
            try
            {
                await _cacheStore.SaveAssemblyAsync(model, VersionInfo.EngineVersion, VersionInfo.AnalysisVersion, optionsHash, ct).ConfigureAwait(false);
            }
            catch { /* Best-effort cache write */ }
        }
        return model;
    }

    private static (bool HasNetModules, bool AllPresentAndMatch) VerifyMultiModuleFastPath(string pathA, string pathB)
    {
        try
        {
            using var fs = new FileStream(pathA, FileMode.Open, FileAccess.Read, FileShare.Read);
            using var pe = new PEReader(fs, PEStreamOptions.Default);
            if (!pe.HasMetadata) return (false, true);
            var mr = pe.GetMetadataReader();
            var modNames = new List<string>();
            foreach (var afh in mr.AssemblyFiles)
            {
                var af = mr.GetAssemblyFile(afh);
                if (af.ContainsMetadata) modNames.Add(mr.GetString(af.Name));
            }
            if (modNames.Count == 0) return (false, true);

            var dirA = Path.GetDirectoryName(pathA) ?? "";
            var dirB = Path.GetDirectoryName(pathB) ?? "";
            foreach (var mn in modNames)
            {
                var ma = Path.Combine(dirA, mn);
                var mb = Path.Combine(dirB, mn);
                if (!File.Exists(ma) || !File.Exists(mb)) return (true, false);
                using var fa = File.OpenRead(ma);
                using var fb = File.OpenRead(mb);
                if (!SHA256.HashData(fa).SequenceEqual(SHA256.HashData(fb))) return (true, false);
            }
            return (true, true);
        }
        catch
        {
            return (true, false);
        }
    }

    private static string FormatGenericParams(IReadOnlyList<GenericParameterModel> gps)
        => gps.Count == 0 ? "" : string.Join("|", gps.Select(g => $"{g.Index}:{g.Attributes}:[{string.Join(",", g.Constraints)}]"));

    private static string ShortHash(string? h) => string.IsNullOrEmpty(h) ? "<none>" : h.Length > 12 ? h[..12] : h;
    private static string MakeId() => Guid.NewGuid().ToString("N")[..10];

    private static DifferenceModel MakeDiff(
        DifferenceType diffType, string asmName, FilePair pair,
        string? modA, string? modB, int? tokA, int? tokB,
        string? typeFullName, string? memberName, string? methodSigKey,
        ChangeCategory category, string desc, string? oldVal, string? newVal,
        AnalysisConfidence confidence)
    {
        var effectiveConfidence = pair.IsHeuristicRename && confidence != AnalysisConfidence.Unknown
            ? AnalysisConfidence.Heuristic
            : confidence;
        var status = diffType == DifferenceType.Unknown ? AnalysisStatus.Unknown : AnalysisStatus.Completed;
        return new DifferenceModel(
            MakeId(), diffType, asmName, pair.RelativePathA, pair.RelativePathB,
            modA, modB, tokA, tokB, typeFullName, memberName, methodSigKey,
            category, desc, oldVal, newVal, effectiveConfidence, status);
    }

    private static int SortOrder(DifferenceType t) => t switch
    {
        DifferenceType.Unknown => 0,
        DifferenceType.Modified => 1,
        DifferenceType.Added => 2,
        DifferenceType.Removed => 3,
        _ => 4
    };
}
