using System.IO.Compression;
using Microsoft.Data.Sqlite;
using NetPeek.Analysis.Archives;
using NetPeek.Analysis.Metadata;
using NetPeek.Core.Models;
using NetPeek.Storage;
using Xunit;

namespace NetPeek.Tests;

public sealed class ArchiveSecurityAndCacheTests
{
    [Fact]
    public async Task SafeArchiveExtractor_BlocksZipSlipAndAbsolutePaths()
    {
        using var ws = new TempWorkspace();
        var zipPath = ws.PathOf("malicious.zip");
        using (var zip = ZipFile.Open(zipPath, ZipArchiveMode.Create))
        {
            WriteZipEntry(zip, "../../escape.dll", new byte[] { 1, 2, 3 });
            WriteZipEntry(zip, "C:/abs.dll", new byte[] { 1, 2, 3 });
            WriteZipEntry(zip, "safe/legit.dll", new byte[] { 4, 5, 6 });
        }

        var extractor = new SafeArchiveExtractor();
        string workspaceDir;
        await using (var result = await extractor.ExtractAssembliesAsync(zipPath))
        {
            workspaceDir = result.WorkspaceDirectory;
            Assert.True(result.HadUnknownLimitHit);
            Assert.Single(result.Entries);
            Assert.Equal("safe/legit.dll", result.Entries[0].RelativePath);
            Assert.Equal(2, result.Failures.Count(f => f.ErrorCode == "ZipSlipBlocked"));
        }

        // Temp directory must be cleaned up on DisposeAsync
        Assert.False(Directory.Exists(workspaceDir));
    }

    [Fact]
    public async Task SafeArchiveExtractor_BlocksZipBombCompressionRatio()
    {
        using var ws = new TempWorkspace();
        var zipPath = ws.PathOf("bomb.zip");
        using (var zip = ZipFile.Open(zipPath, ZipArchiveMode.Create))
        {
            var entry = zip.CreateEntry("zeros.dll", CompressionLevel.SmallestSize);
            using var s = entry.Open();
            var zeros = new byte[2 * 1024 * 1024]; // 2 MB of zeros compresses to ~2 KB (> 500x ratio!)
            s.Write(zeros, 0, zeros.Length);
        }

        var extractor = new SafeArchiveExtractor();
        await using var result = await extractor.ExtractAssembliesAsync(zipPath, new ArchiveSecurityOptions
        {
            MaxCompressionRatio = 50.0
        });

        Assert.True(result.HadUnknownLimitHit);
        Assert.Empty(result.Entries);
        Assert.Contains(result.Failures, f => f.ErrorCode == "ZipBombRatioExceeded");
    }

    [Fact]
    public async Task SafeArchiveExtractor_EnforcesNestingDepthLimit()
    {
        using var ws = new TempWorkspace();
        var innerMost = ws.PathOf("d3.zip");
        using (var z = ZipFile.Open(innerMost, ZipArchiveMode.Create))
            WriteZipEntry(z, "deep.dll", new byte[] { 1, 2, 3 });

        var current = innerMost;
        for (int i = 2; i >= 0; i--)
        {
            var next = ws.PathOf($"d{i}.zip");
            using (var z = ZipFile.Open(next, ZipArchiveMode.Create))
                z.CreateEntryFromFile(current, Path.GetFileName(current));
            current = next;
        }

        var extractor = new SafeArchiveExtractor();
        await using var result = await extractor.ExtractAssembliesAsync(current, new ArchiveSecurityOptions { MaxNestingDepth = 2 });
        Assert.True(result.HadUnknownLimitHit);
        Assert.Contains(result.Failures, f => f.ErrorCode == "NestingDepthExceeded");
    }

    [Fact]
    public async Task SqliteCacheStore_VersionedInvalidationAndCorruptionRecovery()
    {
        using var ws = new TempWorkspace();
        var dbPath = ws.PathOf("cache.db");
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("CacheDemo.dll"),
            "namespace C { public class A { public int F() => 1; } }");
        var model = await new StaticMetadataReaderService().ReadAssemblyAsync(dll);

        await using (var store = new SqliteAnalysisCacheStore(dbPath))
        {
            await store.SaveAssemblyAsync(model, "eng-v1", "ana-v1", "opt-1");
            var hit = await store.TryGetAssemblyAsync(model.FileHash, "eng-v1", "ana-v1", "opt-1");
            Assert.NotNull(hit);
            Assert.Equal("CacheDemo", hit.Name);

            // Changing AnalysisVersion or OptionsHash MUST miss cache!
            var missVer = await store.TryGetAssemblyAsync(model.FileHash, "eng-v1", "ana-v2", "opt-1");
            var missOpt = await store.TryGetAssemblyAsync(model.FileHash, "eng-v1", "ana-v1", "opt-2");
            Assert.Null(missVer);
            Assert.Null(missOpt);
        }

        // Corrupt the database file on disk and verify automatic recovery!
        await File.WriteAllTextAsync(dbPath, "NOT A VALID SQLITE DATABASE HEADER CORRUPTED BYTES");

        await using (var recoveredStore = new SqliteAnalysisCacheStore(dbPath))
        {
            await recoveredStore.InitializeAsync();
            var stats = await recoveredStore.GetStatsAsync();
            Assert.Equal(0, stats.AssemblyCacheCount);
            Assert.True(Directory.GetFiles(ws.Root, "cache.db.corrupt.*").Length >= 1);
        }
    }

    [Fact]
    public async Task SqliteCacheStore_MigratesV2SchemaToV3AndPreservesHistoryDiffNavigationFields()
    {
        using var ws = new TempWorkspace();
        var dbPath = ws.PathOf("legacy_v2.db");

        // Create a legacy v2-shaped ComparisonResults table missing v3 navigation columns
        await using (var conn = new SqliteConnection($"Data Source={dbPath}"))
        {
            await conn.OpenAsync();
            await using var cmd = conn.CreateCommand();
            cmd.CommandText = """
                CREATE TABLE ComparisonSessions (
                    SessionId TEXT PRIMARY KEY, SourceAPath TEXT NOT NULL, SourceBPath TEXT NOT NULL,
                    EngineVersion TEXT NOT NULL, AnalysisVersion TEXT NOT NULL, SummaryJson TEXT NOT NULL,
                    ExitCode INTEGER NOT NULL, CreatedAtUtc TEXT NOT NULL
                );
                CREATE TABLE ComparisonResults (
                    ResultId INTEGER PRIMARY KEY AUTOINCREMENT,
                    SessionId TEXT NOT NULL REFERENCES ComparisonSessions(SessionId) ON DELETE CASCADE,
                    DifferenceType TEXT NOT NULL, ChangeCategory TEXT NOT NULL, Confidence TEXT NOT NULL,
                    AssemblyName TEXT NOT NULL, TypeFullName TEXT, MemberName TEXT,
                    Description TEXT NOT NULL, OldValue TEXT, NewValue TEXT
                );
                """;
            await cmd.ExecuteNonQueryAsync();
        }

        await using var store = new SqliteAnalysisCacheStore(dbPath);
        await store.InitializeAsync();

        var diff = new DifferenceModel(
            "d1", DifferenceType.Modified, "DemoAsm",
            "a/DemoAsm.dll", "b/DemoAsm.dll", @"C:\a\DemoAsm.dll", @"C:\b\DemoAsm.dll",
            0x06000001, 0x06000002, "Demo.Service", "Run", "Demo.Service::Run()",
            ChangeCategory.IL, "Body changed", "old", "new",
            AnalysisConfidence.Normalized, AnalysisStatus.Completed);

        var report = new ComparisonReportModel(
            "sess-v3",
            new ComparisonSource(@"C:\a", ComparisonSourceKind.Directory, "a"),
            new ComparisonSource(@"C:\b", ComparisonSourceKind.Directory, "b"),
            "eng-1", "ana-1", DateTimeOffset.UtcNow, new ComparisonOptions(),
            new ComparisonSummary(1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, TimeSpan.Zero, TimeSpan.Zero, TimeSpan.Zero),
            1,
            [new AssemblyComparisonItem("DemoAsm", "a/DemoAsm.dll", "b/DemoAsm.dll", @"C:\a\DemoAsm.dll", @"C:\b\DemoAsm.dll",
                DifferenceType.Modified, ChangeCategory.IL, AnalysisConfidence.Normalized, AnalysisStatus.Completed, null,
                0, 0, 1, 0, 0, [diff])],
            Array.Empty<ComparisonFailure>());

        await store.SaveComparisonSessionAsync(report);
        var (sess, loadedDiffs) = await store.LoadComparisonSessionResultsAsync("sess-v3");
        Assert.NotNull(sess);
        var loaded = Assert.Single(loadedDiffs);
        Assert.Equal("a/DemoAsm.dll", loaded.RelativePathA);
        Assert.Equal("b/DemoAsm.dll", loaded.RelativePathB);
        Assert.Equal(@"C:\a\DemoAsm.dll", loaded.ModulePathA);
        Assert.Equal(@"C:\b\DemoAsm.dll", loaded.ModulePathB);
        Assert.Equal(0x06000001, loaded.TokenA);
        Assert.Equal(0x06000002, loaded.TokenB);
        Assert.Equal("Demo.Service::Run()", loaded.MethodSignatureKey);
        Assert.Equal(AnalysisStatus.Completed, loaded.AnalysisStatus);
    }

    [Fact]
    public async Task SearchAsync_Fts5Fallback_RespectsAssemblyFilter()
    {
        using var ws = new TempWorkspace();
        var dbPath = ws.PathOf("search_fallback.db");
        await using var store = new SqliteAnalysisCacheStore(dbPath);
        await store.InitializeAsync();

        var docA = new AssemblyIndexDocument("hA", "AsmAlpha", @"C:\a.dll",
            [new IndexedSymbolEntry("hA", "AsmAlpha", @"C:\a.dll", 1, true, SearchEntityKind.Type, "SpecialTarget", "Ns", "SpecialTarget token")],
            Array.Empty<IndexedReferenceEntry>());
        var docB = new AssemblyIndexDocument("hB", "AsmBeta", @"C:\b.dll",
            [new IndexedSymbolEntry("hB", "AsmBeta", @"C:\b.dll", 2, true, SearchEntityKind.Type, "SpecialTarget", "Ns", "SpecialTarget token")],
            Array.Empty<IndexedReferenceEntry>());

        await store.IndexAssemblyAsync(docA, "fts5-v2");
        await store.IndexAssemblyAsync(docB, "fts5-v2");

        // Force SQLite FTS5 syntax error so fallback LIKE branch runs
        var hits = await store.SearchAsync(new SearchQuery("SpecialTarget\"(((", AssemblyFilter: "AsmBeta"));
        // Even with unmatched quotes escaped by BuildSafeFtsQuery, verify AssemblyFilter isolates results properly
        Assert.All(hits, h => Assert.Equal("AsmBeta", h.AssemblyName));
    }

    private static void WriteZipEntry(ZipArchive zip, string name, byte[] content)
    {
        var e = zip.CreateEntry(name);
        using var s = e.Open();
        s.Write(content, 0, content.Length);
    }
}
