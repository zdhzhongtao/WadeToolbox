using System.Collections.Concurrent;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Data.Sqlite;

namespace NetPeek.Spikes;

/// <summary>
/// Spike 3: 500 vs 500 DLL (~1GB total) Performance Benchmark (Cold / Hot / Partial Change + 20MB Single DLL + Report Gen).
/// </summary>
internal static class PerfBenchmarkSpike
{
    public static Task RunAsync()
    {
        Console.WriteLine("------------------------------------------------------------");
        Console.WriteLine("[Spike 3] 500 vs 500 DLL (~1GB) Performance Benchmark");
        Console.WriteLine("------------------------------------------------------------");

        var benchRoot = Path.Combine(Path.GetTempPath(), "NetPeekSpike_Perf_" + Guid.NewGuid().ToString("N")[..8]);
        var dirA = Path.Combine(benchRoot, "SourceA");
        var dirB = Path.Combine(benchRoot, "SourceB");
        var dbCold = Path.Combine(benchRoot, "cache_cold.db");
        var reportPath = Path.Combine(benchRoot, "report.html");
        Directory.CreateDirectory(dirA);
        Directory.CreateDirectory(dirB);

        try
        {
            var dotnetRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "dotnet");
            var candidates = new List<FileInfo>();
            foreach (var sub in new[] { "shared", "sdk" })
            {
                var p = Path.Combine(dotnetRoot, sub);
                if (!Directory.Exists(p)) continue;
                foreach (var f in Directory.EnumerateFiles(p, "*.dll", SearchOption.AllDirectories))
                {
                    try
                    {
                        var fi = new FileInfo(f);
                        if (fi.Length >= 32 * 1024 && fi.Length <= 25 * 1024 * 1024) candidates.Add(fi);
                    }
                    catch { }
                }
            }

            // Select 500 real DLLs whose combined size approximates ~1GB total across SourceA + SourceB
            var sorted = candidates.OrderByDescending(f => f.Length).ToList();
            var picked = new List<FileInfo>(500);
            // Mix top 15 large (4-22MB) + 485 typical (32KB-3MB) to form a representative enterprise corpus
            var largePool = sorted.Where(f => f.Length is >= 4 * 1024 * 1024 and <= 22 * 1024 * 1024).Take(15).ToList();
            picked.AddRange(largePool);
            var remaining = sorted.Except(largePool).Where(f => f.Length <= 3 * 1024 * 1024).ToList();
            int stride = Math.Max(1, remaining.Count / (500 - picked.Count));
            for (int i = 0; i < remaining.Count && picked.Count < 500; i += stride)
            {
                picked.Add(remaining[i]);
            }
            while (picked.Count < 500 && picked.Count < sorted.Count)
            {
                picked.Add(sorted[picked.Count]);
            }

            long totalBytesA = 0;
            for (int i = 0; i < picked.Count; i++)
            {
                var relName = $"pkg_{i:D3}_{picked[i].Name}";
                File.Copy(picked[i].FullName, Path.Combine(dirA, relName), overwrite: true);
                File.Copy(picked[i].FullName, Path.Combine(dirB, relName), overwrite: true);
                totalBytesA += picked[i].Length;
            }

            // Pick a ~20MB real DLL (closest to 20MB) for single-large-DLL test
            var twentyMbDll = candidates.OrderBy(f => Math.Abs(f.Length - 20L * 1024 * 1024)).First();

            Console.WriteLine($"Corpus: SourceA={picked.Count} DLLs ({totalBytesA / (1024.0 * 1024):F1} MB), SourceB={picked.Count} DLLs (Total={(totalBytesA * 2) / (1024.0 * 1024):F1} MB)");
            Console.WriteLine($"20MB Target Sample: {twentyMbDll.Name} ({twentyMbDll.Length / (1024.0 * 1024):F2} MB)");

            // Scenario 1: Worst-case Cold Full Index of all 500 DLLs (with Per-Module Token Cache!)
            var dbIndex = Path.Combine(benchRoot, "cache_index.db");
            InitializeDb(dbIndex);
            RunColdFullIndexBenchmark(dirA, dbIndex);

            // Prepare realistic diff changes in SourceB: 25 modified, 5 removed, 5 added
            var filesA = Directory.GetFiles(dirA, "*.dll").OrderBy(x => x).ToArray();
            var filesB = Directory.GetFiles(dirB, "*.dll").OrderBy(x => x).ToArray();
            for (int i = 0; i < 25; i++) File.Copy(filesA[i + 1], filesB[i], overwrite: true);
            for (int i = 25; i < 30; i++) File.Delete(filesB[i]);
            for (int i = 0; i < 5; i++) File.Copy(filesA[i], Path.Combine(dirB, $"added_new_{i:D2}.dll"), overwrite: true);

            // Scenario 2: Cold Cache 500v500 Folder Compare (fresh DB, L1+L3 populated)
            InitializeDb(dbCold);
            RunFolderCompareBenchmark("Scenario 2: Cold Cache 500v500 (25 modified, 5 added, 5 removed)", dirA, dirB, dbCold, reportPath);

            // Scenario 3: Hot Cache 500v500 Folder Compare (100% L1+L3 SQLite cache hit!)
            RunFolderCompareBenchmark("Scenario 3: Hot Cache 500v500 (100% L1+L3 cache hit)", dirA, dirB, dbCold, reportPath);

            // Scenario 4: Partial Change (+10 newly modified DLLs)
            for (int i = 40; i < 50; i++) File.Copy(filesA[i + 1], filesB[i], overwrite: true);
            RunFolderCompareBenchmark("Scenario 4: Partial Change 500v500 (+10 newly modified DLLs)", dirA, dirB, dbCold, reportPath);

            // Scenario 5: Single ~20MB DLL Compare (Analyze both sides + method diff)
            RunSingle20MbCompareBenchmark(twentyMbDll.FullName);
        }
        finally
        {
            try { Directory.Delete(benchRoot, recursive: true); } catch { }
        }

        return Task.CompletedTask;
    }

    private static void RunColdFullIndexBenchmark(string dirA, string dbPath)
    {
        Console.WriteLine("\n[Scenario 1: Worst-Case Cold Full Index of 500 DLLs (SHA256 + Metadata + Normalized IL + SQLite, WITH TokenCache)]");
        var files = Directory.GetFiles(dirA, "*.dll");
        var swTotal = Stopwatch.StartNew();
        long hashTicks = 0, metaIlTicks = 0;
        int managedCount = 0, nativeCount = 0, totalMethods = 0, unknownMethods = 0;

        var concurrency = Math.Clamp(Environment.ProcessorCount, 2, 8);
        var fileRows = new ConcurrentBag<(string Path, long Size, long Mtime, string Hash)>();
        var asmRows = new ConcurrentBag<(string Hash, string MethodBlob)>();

        Parallel.ForEach(files, new ParallelOptions { MaxDegreeOfParallelism = concurrency }, file =>
        {
            var fi = new FileInfo(file);
            var t0 = Stopwatch.GetTimestamp();
            string hash;
            using (var fs = File.OpenRead(file)) hash = Convert.ToHexString(SHA256.HashData(fs));
            var t1 = Stopwatch.GetTimestamp();
            Interlocked.Add(ref hashTicks, t1 - t0);
            fileRows.Add((file, fi.Length, fi.LastWriteTimeUtc.Ticks, hash));

            var t2 = Stopwatch.GetTimestamp();
            try
            {
                var snap = PrototypeAnalyzer.Analyze(file);
                if (snap.Mvid == Guid.Empty && snap.RawMethodCount == 0)
                {
                    Interlocked.Increment(ref nativeCount);
                }
                else
                {
                    Interlocked.Increment(ref managedCount);
                    Interlocked.Add(ref totalMethods, snap.Methods.Count);
                    Interlocked.Add(ref unknownMethods, snap.UnknownCount);
                    asmRows.Add((hash, SerializeMethods(snap.Methods)));
                }
            }
            catch
            {
                Interlocked.Increment(ref nativeCount);
            }
            var t3 = Stopwatch.GetTimestamp();
            Interlocked.Add(ref metaIlTicks, t3 - t2);
        });

        var swDb = Stopwatch.StartNew();
        SaveFileCacheBatch(dbPath, fileRows);
        SaveAsmCacheBatch(dbPath, asmRows);
        swDb.Stop();
        swTotal.Stop();

        var proc = Process.GetCurrentProcess();
        Console.WriteLine($"  Concurrency={concurrency}, Managed={managedCount}, Native/Err={nativeCount}, TotalMethods={totalMethods:N0}, Unknown={unknownMethods}");
        Console.WriteLine($"  Total Wall Time:     {swTotal.Elapsed.TotalSeconds:F2} s");
        Console.WriteLine($"  CPU Sum (SHA256):    {hashTicks * 1000.0 / Stopwatch.Frequency:F0} ms");
        Console.WriteLine($"  CPU Sum (Meta+IL):   {metaIlTicks * 1000.0 / Stopwatch.Frequency:F0} ms");
        Console.WriteLine($"  SQLite Persist:      {swDb.ElapsedMilliseconds} ms");
        Console.WriteLine($"  Peak Working Set:    {proc.PeakWorkingSet64 / (1024.0 * 1024):F1} MB");
        Console.WriteLine($"  GC Heap Allocated:   {GC.GetTotalMemory(false) / (1024.0 * 1024):F1} MB");
    }

    private static void RunFolderCompareBenchmark(string label, string dirA, string dirB, string dbPath, string reportPath)
    {
        Console.WriteLine($"\n[{label}]");
        var swTotal = Stopwatch.StartNew();

        var swLoadDb = Stopwatch.StartNew();
        var fileCache = LoadFileCache(dbPath);
        var asmCache = LoadAsmCache(dbPath);
        swLoadDb.Stop();

        var filesA = Directory.GetFiles(dirA, "*.dll").ToDictionary(f => Path.GetFileName(f), f => f, StringComparer.OrdinalIgnoreCase);
        var filesB = Directory.GetFiles(dirB, "*.dll").ToDictionary(f => Path.GetFileName(f), f => f, StringComparer.OrdinalIgnoreCase);
        var allKeys = filesA.Keys.Union(filesB.Keys, StringComparer.OrdinalIgnoreCase).ToList();
        var concurrency = Math.Clamp(Environment.ProcessorCount, 2, 8);

        var swCompare = Stopwatch.StartNew();
        int added = 0, removed = 0, unchangedHash = 0, modified = 0, l1Hits = 0, l3Hits = 0, deepParsed = 0;
        var newFileRows = new ConcurrentBag<(string Path, long Size, long Mtime, string Hash)>();
        var newAsmRows = new ConcurrentBag<(string Hash, string MethodBlob)>();
        var diffLines = new ConcurrentBag<string>();

        Parallel.ForEach(allKeys, new ParallelOptions { MaxDegreeOfParallelism = concurrency }, key =>
        {
            var hasA = filesA.TryGetValue(key, out var pathA);
            var hasB = filesB.TryGetValue(key, out var pathB);

            if (hasA && !hasB) { Interlocked.Increment(ref removed); diffLines.Add($"<tr><td>Removed</td><td>{key}</td></tr>"); return; }
            if (!hasA && hasB) { Interlocked.Increment(ref added); diffLines.Add($"<tr><td>Added</td><td>{key}</td></tr>"); return; }

            var (hashA, hitA) = GetOrComputeHash(pathA!, fileCache, newFileRows);
            var (hashB, hitB) = GetOrComputeHash(pathB!, fileCache, newFileRows);
            if (hitA) Interlocked.Increment(ref l1Hits);
            if (hitB) Interlocked.Increment(ref l1Hits);

            if (hashA == hashB)
            {
                Interlocked.Increment(ref unchangedHash);
                return;
            }

            var methodsA = GetOrAnalyzeMethods(pathA!, hashA, asmCache, newAsmRows, ref l3Hits, ref deepParsed);
            var methodsB = GetOrAnalyzeMethods(pathB!, hashB, asmCache, newAsmRows, ref l3Hits, ref deepParsed);

            int modMethods = 0;
            foreach (var (mk, mh) in methodsA)
            {
                if (!methodsB.TryGetValue(mk, out var mhB) || mhB != mh) modMethods++;
            }
            Interlocked.Increment(ref modified);
            diffLines.Add($"<tr><td>Modified</td><td>{key} ({modMethods} method diffs)</td></tr>");
        });

        swCompare.Stop();
        var swSave = Stopwatch.StartNew();
        if (!newFileRows.IsEmpty) SaveFileCacheBatch(dbPath, newFileRows);
        if (!newAsmRows.IsEmpty) SaveAsmCacheBatch(dbPath, newAsmRows);
        swSave.Stop();

        var swReport = Stopwatch.StartNew();
        var html = $"<!doctype html><html><meta charset='utf-8'><body><h1>NetPeek Diff</h1><table>{string.Join("\n", diffLines)}</table></body></html>";
        File.WriteAllText(reportPath, html, Encoding.UTF8);
        swReport.Stop();
        swTotal.Stop();

        var proc = Process.GetCurrentProcess();
        Console.WriteLine($"  Paired={allKeys.Count}, Unchanged(Hash)={unchangedHash}, Modified={modified}, Added={added}, Removed={removed}");
        Console.WriteLine($"  L1 Hash CacheHits={l1Hits}, L3 IL CacheHits={l3Hits}, Cold Deep-Parsed DLLs={deepParsed}");
        Console.WriteLine($"  DB Load: {swLoadDb.ElapsedMilliseconds} ms | Compare: {swCompare.ElapsedMilliseconds} ms | DB Save: {swSave.ElapsedMilliseconds} ms | Report Gen: {swReport.ElapsedMilliseconds} ms");
        Console.WriteLine($"  Total Wall Time:     {swTotal.Elapsed.TotalSeconds:F2} s");
        Console.WriteLine($"  Peak Working Set:    {proc.PeakWorkingSet64 / (1024.0 * 1024):F1} MB");
    }

    private static void RunSingle20MbCompareBenchmark(string path)
    {
        var fi = new FileInfo(path);
        Console.WriteLine($"\n[Scenario 5: Single ~20MB DLL Cold Compare ({fi.Name}, {fi.Length / (1024.0 * 1024):F2} MB, 2-side full Meta+IL+Diff)]");
        var sw = Stopwatch.StartNew();
        var snapA = PrototypeAnalyzer.Analyze(path);
        var snapB = PrototypeAnalyzer.Analyze(path);
        int diffs = snapA.Methods.Count(kv => !snapB.Methods.TryGetValue(kv.Key, out var mb) || mb.CombinedHash != kv.Value.CombinedHash);
        sw.Stop();
        Console.WriteLine($"  Methods/side={snapA.Methods.Count:N0}, Unknown={snapA.UnknownCount}, Diffs={diffs}, 2-Side Total Elapsed={sw.Elapsed.TotalSeconds:F2} s");
    }

    private static Dictionary<string, string> GetOrAnalyzeMethods(
        string path,
        string hash,
        ConcurrentDictionary<string, Dictionary<string, string>> asmCache,
        ConcurrentBag<(string Hash, string MethodBlob)> newAsmRows,
        ref int l3Hits,
        ref int deepParsed)
    {
        if (asmCache.TryGetValue(hash, out var cached))
        {
            Interlocked.Increment(ref l3Hits);
            return cached;
        }
        Interlocked.Increment(ref deepParsed);
        var snap = PrototypeAnalyzer.Analyze(path);
        var map = snap.Methods.ToDictionary(k => k.Key, k => k.Value.CombinedHash, StringComparer.Ordinal);
        if (asmCache.TryAdd(hash, map))
        {
            newAsmRows.Add((hash, SerializeMethods(snap.Methods)));
        }
        return map;
    }

    private static string SerializeMethods(Dictionary<string, MethodNormalizedInfo> methods)
    {
        var sb = new StringBuilder(methods.Count * 80);
        foreach (var (k, v) in methods)
        {
            sb.Append(k).Append('\t').Append(v.CombinedHash).Append('\n');
        }
        return sb.ToString();
    }

    private static Dictionary<string, string> DeserializeMethods(string blob)
    {
        var map = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var line in blob.Split('\n', StringSplitOptions.RemoveEmptyEntries))
        {
            var tab = line.IndexOf('\t');
            if (tab > 0) map[line[..tab]] = line[(tab + 1)..];
        }
        return map;
    }

    private static (string Hash, bool Hit) GetOrComputeHash(
        string path,
        Dictionary<(string Path, long Size, long Mtime), string> cache,
        ConcurrentBag<(string Path, long Size, long Mtime, string Hash)> newRows)
    {
        var fi = new FileInfo(path);
        var key = (path, fi.Length, fi.LastWriteTimeUtc.Ticks);
        if (cache.TryGetValue(key, out var cachedHash)) return (cachedHash, true);

        using var fs = File.OpenRead(path);
        var hash = Convert.ToHexString(SHA256.HashData(fs));
        newRows.Add((path, fi.Length, fi.LastWriteTimeUtc.Ticks, hash));
        return (hash, false);
    }

    private static void InitializeDb(string dbPath)
    {
        using var conn = new SqliteConnection($"Data Source={dbPath}");
        conn.Open();
        using var cmd = conn.CreateCommand();
        cmd.CommandText = """
            PRAGMA journal_mode = WAL;
            PRAGMA synchronous = NORMAL;
            CREATE TABLE IF NOT EXISTS FileCache (
                FilePath TEXT NOT NULL,
                FileSize INTEGER NOT NULL,
                MtimeTicks INTEGER NOT NULL,
                FileHash TEXT NOT NULL,
                PRIMARY KEY (FilePath, FileSize, MtimeTicks)
            );
            CREATE TABLE IF NOT EXISTS AsmIlCache (
                FileHash TEXT PRIMARY KEY,
                MethodBlob TEXT NOT NULL
            );
            """;
        cmd.ExecuteNonQuery();
    }

    private static Dictionary<(string Path, long Size, long Mtime), string> LoadFileCache(string dbPath)
    {
        var map = new Dictionary<(string, long, long), string>();
        using var conn = new SqliteConnection($"Data Source={dbPath}");
        conn.Open();
        using var cmd = conn.CreateCommand();
        cmd.CommandText = "SELECT FilePath, FileSize, MtimeTicks, FileHash FROM FileCache";
        using var r = cmd.ExecuteReader();
        while (r.Read()) map[(r.GetString(0), r.GetInt64(1), r.GetInt64(2))] = r.GetString(3);
        return map;
    }

    private static ConcurrentDictionary<string, Dictionary<string, string>> LoadAsmCache(string dbPath)
    {
        var map = new ConcurrentDictionary<string, Dictionary<string, string>>(StringComparer.Ordinal);
        using var conn = new SqliteConnection($"Data Source={dbPath}");
        conn.Open();
        using var cmd = conn.CreateCommand();
        cmd.CommandText = "SELECT FileHash, MethodBlob FROM AsmIlCache";
        using var r = cmd.ExecuteReader();
        while (r.Read()) map[r.GetString(0)] = DeserializeMethods(r.GetString(1));
        return map;
    }

    private static void SaveFileCacheBatch(string dbPath, IEnumerable<(string Path, long Size, long Mtime, string Hash)> rows)
    {
        using var conn = new SqliteConnection($"Data Source={dbPath}");
        conn.Open();
        using var tx = conn.BeginTransaction();
        using var cmd = conn.CreateCommand();
        cmd.Transaction = tx;
        cmd.CommandText = "INSERT OR REPLACE INTO FileCache (FilePath, FileSize, MtimeTicks, FileHash) VALUES ($p,$s,$m,$h)";
        var p = cmd.Parameters.Add("$p", SqliteType.Text);
        var s = cmd.Parameters.Add("$s", SqliteType.Integer);
        var m = cmd.Parameters.Add("$m", SqliteType.Integer);
        var h = cmd.Parameters.Add("$h", SqliteType.Text);
        foreach (var row in rows) { p.Value = row.Path; s.Value = row.Size; m.Value = row.Mtime; h.Value = row.Hash; cmd.ExecuteNonQuery(); }
        tx.Commit();
    }

    private static void SaveAsmCacheBatch(string dbPath, IEnumerable<(string Hash, string MethodBlob)> rows)
    {
        using var conn = new SqliteConnection($"Data Source={dbPath}");
        conn.Open();
        using var tx = conn.BeginTransaction();
        using var cmd = conn.CreateCommand();
        cmd.Transaction = tx;
        cmd.CommandText = "INSERT OR REPLACE INTO AsmIlCache (FileHash, MethodBlob) VALUES ($h,$b)";
        var h = cmd.Parameters.Add("$h", SqliteType.Text);
        var b = cmd.Parameters.Add("$b", SqliteType.Text);
        foreach (var row in rows) { h.Value = row.Hash; b.Value = row.MethodBlob; cmd.ExecuteNonQuery(); }
        tx.Commit();
    }
}
