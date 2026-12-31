using NetPeek.Analysis.Metadata;
using NetPeek.Core.Models;
using NetPeek.Storage;
using Xunit;

namespace NetPeek.Tests;

public sealed class RecentFilesAndQuotaTests
{
    [Fact]
    public void UserPreferencesStore_RecentOpen_DeduplicatesCapsAt15AndAtomicRoundTrips()
    {
        using var ws = new TempWorkspace();
        var settingsPath = ws.PathOf("settings.json");
        var store = new UserPreferencesStore(settingsPath);
        var prefs = new UserPreferences();
        var t0 = new DateTimeOffset(2026, 12, 30, 8, 0, 0, TimeSpan.Zero);

        // Add 18 distinct items (mix of File, Folder, SolutionZip)
        for (int i = 0; i < 18; i++)
        {
            var kind = (i % 3) switch
            {
                0 => RecentOpenKind.File,
                1 => RecentOpenKind.Folder,
                _ => RecentOpenKind.SolutionZip
            };
            var path = kind switch
            {
                RecentOpenKind.Folder => ws.PathOf($"dir_{i}") + Path.DirectorySeparatorChar,
                RecentOpenKind.SolutionZip => ws.PathOf($"sol_{i}.zip"),
                _ => ws.PathOf($"lib_{i}.dll")
            };
            Assert.True(UserPreferencesStore.RecordRecentOpen(prefs, path, kind, t0.AddMinutes(i)));
        }

        Assert.Equal(UserPreferencesStore.MaxRecentEntries, prefs.RecentOpenEntries.Count);

        // Re-open lib_3.dll with different casing -> must move to top without duplicating
        var duplicatePath = ws.PathOf("LIB_3.DLL");
        Assert.True(UserPreferencesStore.RecordRecentOpen(prefs, duplicatePath, RecentOpenKind.File, t0.AddMinutes(99)));
        Assert.Equal(UserPreferencesStore.MaxRecentEntries, prefs.RecentOpenEntries.Count);
        Assert.Equal(Path.GetFullPath(duplicatePath), prefs.RecentOpenEntries[0].Path, ignoreCase: true);

        // Save atomically and ensure no leftover .tmp files exist
        store.Save(prefs);
        Assert.Empty(Directory.GetFiles(ws.Root, "*.tmp"));

        var loaded = store.Load();
        Assert.Equal(UserPreferencesStore.MaxRecentEntries, loaded.RecentOpenEntries.Count);
        Assert.Equal(RecentOpenKind.File, loaded.RecentOpenEntries[0].Kind);
        Assert.Contains(loaded.RecentOpenEntries, e => e.Kind == RecentOpenKind.Folder);
        Assert.Contains(loaded.RecentOpenEntries, e => e.Kind == RecentOpenKind.SolutionZip);
    }

    [Fact]
    public void UserPreferencesStore_Sanitize_DropsCorruptAndTempEntries_MigratesLegacyRecentFiles()
    {
        using var ws = new TempWorkspace();
        var settingsPath = ws.PathOf("legacy.json");
        var store = new UserPreferencesStore(settingsPath);
        var validDll = ws.PathOf("valid.dll");
        var tempZipDll = Path.Combine(ws.Root, "NetPeek", "Temp", "extract123", "plugin.dll");

        var prefs = new UserPreferences
        {
            RecentFiles = [validDll, "", "bad\0path.dll", tempZipDll],
            CacheMaxSizeMb = 99999
        };

        store.Save(prefs);
        var loaded = store.Load();

        Assert.Equal(UserPreferencesStore.MaxCacheMaxSizeMb, loaded.CacheMaxSizeMb);
        var single = Assert.Single(loaded.RecentOpenEntries);
        Assert.Equal(Path.GetFullPath(validDll), single.Path);
        Assert.Equal(RecentOpenKind.File, single.Kind);

        Assert.True(UserPreferencesStore.RemoveRecentOpen(loaded, validDll));
        Assert.Empty(loaded.RecentOpenEntries);

        Assert.True(UserPreferencesStore.RecordRecentOpen(loaded, validDll, RecentOpenKind.File));
        UserPreferencesStore.ClearRecentOpen(loaded);
        Assert.Empty(loaded.RecentOpenEntries);
        Assert.Empty(loaded.RecentFiles);
    }

    [Fact]
    public async Task SqliteCacheStore_CacheMaxSizeMb_DefaultsTo512AndClampsRange()
    {
        using var ws = new TempWorkspace();
        await using var store = new SqliteAnalysisCacheStore(ws.PathOf("quota_clamp.db"));
        Assert.Equal(512, store.CacheMaxSizeMb);

        store.CacheMaxSizeMb = 10;
        Assert.Equal(64, store.CacheMaxSizeMb);

        store.CacheMaxSizeMb = 10000;
        Assert.Equal(4096, store.CacheMaxSizeMb);

        store.CacheMaxSizeMb = 256;
        var stats = await store.GetStatsAsync();
        Assert.Equal(256, stats.MaxSizeMb);
    }

    [Fact]
    public async Task SqliteCacheStore_EnforceQuota_EvictsLeastRecentlyAccessedAndReclaimsSpace()
    {
        using var ws = new TempWorkspace();
        var dbPath = ws.PathOf("quota_lru.db");
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("QuotaSeed.dll"),
            "namespace Quota { public sealed class Seed { public int Value() => 7; } }");
        var baseModel = await new StaticMetadataReaderService().ReadAssemblyAsync(dll);

        // Attach large incompressible-ish synthetic metadata payload so each cached entry occupies noticeable DB pages
        AssemblyModel MakeLargeModel(string hash, string name, int seed)
        {
            var attrs = new List<CustomAttributeModel>(120);
            var rng = new Random(seed);
            var buf = new byte[1024];
            for (int i = 0; i < 120; i++)
            {
                rng.NextBytes(buf);
                attrs.Add(new CustomAttributeModel($"Attr{i}", Convert.ToBase64String(buf), $"H{i}"));
            }
            return baseModel with
            {
                FileHash = hash,
                Name = name,
                CustomAttributes = attrs
            };
        }

        await using var store = new SqliteAnalysisCacheStore(dbPath);
        await store.InitializeAsync();

        var m1 = MakeLargeModel("HASH_1", "AsmOne", 101);
        var m2 = MakeLargeModel("HASH_2", "AsmTwo", 202);
        var m3 = MakeLargeModel("HASH_3", "AsmThree", 303);

        await store.SaveAssemblyAsync(m1, "eng-1", "ana-1", "opt-1");
        await Task.Delay(25);
        await store.SaveAssemblyAsync(m2, "eng-1", "ana-1", "opt-1");
        await Task.Delay(25);
        await store.SaveAssemblyAsync(m3, "eng-1", "ana-1", "opt-1");
        await Task.Delay(25);

        // Touch m1 via read so its LastAccessedAtUtc becomes newer than m2 and m3
        var hit1 = await store.TryGetAssemblyAsync("HASH_1", "eng-1", "ana-1", "opt-1");
        Assert.NotNull(hit1);

        var before = await store.GetStatsAsync();
        Assert.Equal(3, before.AssemblyCacheCount);
        Assert.True(before.DatabaseSizeBytes > 0);

        // Enforce a quota smaller than the full 3-entry DB so LRU eviction + incremental_vacuum must fire
        long targetBytes = before.DatabaseSizeBytes / 2;
        int evicted = await store.EnforceQuotaBytesAsync(targetBytes);
        Assert.True(evicted >= 1, $"Expected at least 1 evicted entry, got {evicted}");

        var after = await store.GetStatsAsync();
        Assert.True(after.AssemblyCacheCount < before.AssemblyCacheCount);
        Assert.True(after.DatabaseSizeBytes < before.DatabaseSizeBytes,
            $"Expected DB size to shrink from {before.DatabaseSizeBytes} bytes, got {after.DatabaseSizeBytes} bytes");

        // Oldest untouched entry (HASH_2) must be evicted; most recently accessed entry (HASH_1) must remain
        Assert.Null(await store.TryGetAssemblyAsync("HASH_2", "eng-1", "ana-1", "opt-1"));
        Assert.NotNull(await store.TryGetAssemblyAsync("HASH_1", "eng-1", "ana-1", "opt-1"));
    }
}
