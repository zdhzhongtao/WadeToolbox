using System.IO.Compression;
using System.Text;
using System.Text.Json;
using Microsoft.Data.Sqlite;
using Microsoft.Extensions.Logging;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Storage;

/// <summary>
/// SQLite WAL-backed versioned cache, comparison session store, and FTS5 search/reference index (Schema v2).
/// Features:
/// - Versioned 4-tuple cache key (FileHash + EngineVersion + AnalysisVersion + OptionsHash)
/// - SchemaMigrations v1 -> v2 (FTS5 SearchIndex + SymbolReferences + IndexedAssemblies)
/// - Incremental indexing keyed by (FileHash, IndexVersion)
/// - Automatic corruption detection (PRAGMA quick_check) with backup & clean rebuild
/// - Serialized writer gate to eliminate SQLITE_BUSY under parallel analysis
/// </summary>
public sealed class SqliteAnalysisCacheStore : IAnalysisCacheStore, ISearchIndexStore
{
    public const int DefaultCacheMaxSizeMb = UserPreferencesStore.DefaultCacheMaxSizeMb;
    public const int MinCacheMaxSizeMb = UserPreferencesStore.MinCacheMaxSizeMb;
    public const int MaxCacheMaxSizeMb = UserPreferencesStore.MaxCacheMaxSizeMb;

    private const int CurrentSchemaVersion = 2;
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        WriteIndented = false
    };

    private readonly string _dbPath;
    private readonly string _connectionString;
    private readonly ILogger<SqliteAnalysisCacheStore>? _logger;
    private readonly SemaphoreSlim _writeLock = new(1, 1);
    private int _cacheMaxSizeMb;
    private bool _initialized;

    public SqliteAnalysisCacheStore(
        string? databasePath = null,
        ILogger<SqliteAnalysisCacheStore>? logger = null,
        int cacheMaxSizeMb = DefaultCacheMaxSizeMb)
    {
        _dbPath = string.IsNullOrWhiteSpace(databasePath)
            ? Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "NetPeek", "Cache", "netpeek-cache.db")
            : Path.GetFullPath(databasePath);

        _connectionString = new SqliteConnectionStringBuilder
        {
            DataSource = _dbPath,
            Mode = SqliteOpenMode.ReadWriteCreate,
            Cache = SqliteCacheMode.Shared
        }.ToString();
        _logger = logger;
        _cacheMaxSizeMb = Math.Clamp(cacheMaxSizeMb, MinCacheMaxSizeMb, MaxCacheMaxSizeMb);
    }

    public string DatabasePath => _dbPath;
    public static int SchemaVersion => CurrentSchemaVersion;

    public int CacheMaxSizeMb
    {
        get => _cacheMaxSizeMb;
        set => _cacheMaxSizeMb = Math.Clamp(value, MinCacheMaxSizeMb, MaxCacheMaxSizeMb);
    }

    public async Task InitializeAsync(CancellationToken cancellationToken = default)
    {
        if (_initialized) return;
        await _writeLock.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            if (_initialized) return;
            var dir = Path.GetDirectoryName(_dbPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

            try
            {
                await InitializeSchemaCoreAsync(cancellationToken).ConfigureAwait(false);
            }
            catch (SqliteException ex) when (ex.SqliteErrorCode is 11 or 26)
            {
                _logger?.LogWarning(ex, "Corrupt SQLite cache detected at {DbPath}. Rebuilding cleanly.", _dbPath);
                RecoverCorruptDatabase();
                await InitializeSchemaCoreAsync(cancellationToken).ConfigureAwait(false);
            }

            _initialized = true;
        }
        finally
        {
            _writeLock.Release();
        }
    }

    private async Task InitializeSchemaCoreAsync(CancellationToken ct)
    {
        await using var conn = new SqliteConnection(_connectionString);
        await conn.OpenAsync(ct).ConfigureAwait(false);

        await using (var chk = conn.CreateCommand())
        {
            chk.CommandText = "PRAGMA quick_check(1);";
            var res = (await chk.ExecuteScalarAsync(ct).ConfigureAwait(false))?.ToString();
            if (!string.Equals(res, "ok", StringComparison.OrdinalIgnoreCase))
                throw new SqliteException($"PRAGMA quick_check failed: {res}", 11);
        }

        await using var cmd = conn.CreateCommand();
        cmd.CommandText = """
            PRAGMA auto_vacuum = INCREMENTAL;
            PRAGMA journal_mode = WAL;
            PRAGMA synchronous = NORMAL;
            PRAGMA temp_store = MEMORY;
            PRAGMA busy_timeout = 5000;
            PRAGMA foreign_keys = ON;

            CREATE TABLE IF NOT EXISTS SchemaMigrations (
                Version         INTEGER PRIMARY KEY,
                AppliedAtUtc    TEXT NOT NULL,
                Description     TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS FileHashCache (
                FilePath            TEXT NOT NULL,
                FileSize            INTEGER NOT NULL,
                LastModifiedTicks   INTEGER NOT NULL,
                Sha256              TEXT NOT NULL,
                UpdatedAtUtc        TEXT NOT NULL,
                PRIMARY KEY (FilePath, FileSize, LastModifiedTicks)
            );
            CREATE INDEX IF NOT EXISTS IX_FileHashCache_Sha256 ON FileHashCache(Sha256);

            CREATE TABLE IF NOT EXISTS AssemblyCache (
                FileHash            TEXT NOT NULL,
                EngineVersion       TEXT NOT NULL,
                AnalysisVersion     TEXT NOT NULL,
                OptionsHash         TEXT NOT NULL,
                AssemblyName        TEXT NOT NULL,
                PayloadGzip         BLOB NOT NULL,
                PayloadBytes        INTEGER NOT NULL,
                CreatedAtUtc        TEXT NOT NULL,
                LastAccessedAtUtc   TEXT NOT NULL,
                PRIMARY KEY (FileHash, EngineVersion, AnalysisVersion, OptionsHash)
            );
            CREATE INDEX IF NOT EXISTS IX_AssemblyCache_LRU ON AssemblyCache(LastAccessedAtUtc);

            CREATE TABLE IF NOT EXISTS ComparisonSessions (
                SessionId           TEXT PRIMARY KEY,
                SourceAPath         TEXT NOT NULL,
                SourceBPath         TEXT NOT NULL,
                EngineVersion       TEXT NOT NULL,
                AnalysisVersion     TEXT NOT NULL,
                SummaryJson         TEXT NOT NULL,
                ExitCode            INTEGER NOT NULL,
                CreatedAtUtc        TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ComparisonResults (
                ResultId            INTEGER PRIMARY KEY AUTOINCREMENT,
                SessionId           TEXT NOT NULL REFERENCES ComparisonSessions(SessionId) ON DELETE CASCADE,
                DifferenceType      TEXT NOT NULL,
                ChangeCategory      TEXT NOT NULL,
                Confidence          TEXT NOT NULL,
                AssemblyName        TEXT NOT NULL,
                TypeFullName        TEXT,
                MemberName          TEXT,
                Description         TEXT NOT NULL,
                OldValue            TEXT,
                NewValue            TEXT,
                RelativePathA       TEXT,
                RelativePathB       TEXT,
                ModulePathA         TEXT,
                ModulePathB         TEXT,
                TokenA              INTEGER,
                TokenB              INTEGER,
                MethodSignatureKey  TEXT,
                AnalysisStatus      TEXT
            );
            CREATE INDEX IF NOT EXISTS IX_CompResults_Session ON ComparisonResults(SessionId, DifferenceType, ChangeCategory);

            INSERT OR IGNORE INTO SchemaMigrations (Version, AppliedAtUtc, Description)
            VALUES (1, datetime('now'), 'Initial P2/P3 WAL cache and comparison session schema');

            -- Schema v2: P4 FTS5 full-text search & static reference index
            CREATE TABLE IF NOT EXISTS IndexedAssemblies (
                FileHash        TEXT NOT NULL,
                IndexVersion    TEXT NOT NULL,
                AssemblyName    TEXT NOT NULL,
                ModuleFilePath  TEXT NOT NULL,
                IndexedAtUtc    TEXT NOT NULL,
                PRIMARY KEY (FileHash, IndexVersion)
            );

            CREATE TABLE IF NOT EXISTS SymbolReferences (
                RefId               INTEGER PRIMARY KEY AUTOINCREMENT,
                FileHash            TEXT NOT NULL,
                SourceAssemblyName  TEXT NOT NULL,
                SourceModulePath    TEXT NOT NULL,
                SourceMemberToken   INTEGER NOT NULL,
                SourceTypeFullName  TEXT NOT NULL,
                SourceMemberName    TEXT NOT NULL,
                TargetKey           TEXT NOT NULL,
                ReferenceKind       TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS IX_SymRefs_Target ON SymbolReferences(TargetKey, ReferenceKind);
            CREATE INDEX IF NOT EXISTS IX_SymRefs_Source ON SymbolReferences(SourceTypeFullName, SourceMemberName);
            CREATE INDEX IF NOT EXISTS IX_SymRefs_FileHash ON SymbolReferences(FileHash);

            CREATE VIRTUAL TABLE IF NOT EXISTS SearchIndex USING fts5(
                FileHash UNINDEXED,
                AssemblyName UNINDEXED,
                ModuleFilePath UNINDEXED,
                MetadataToken UNINDEXED,
                IsType UNINDEXED,
                EntityKind UNINDEXED,
                DisplayName,
                ContainerName,
                BodyText,
                tokenize = 'unicode61 tokenchars ''._$<>'''
            );

            INSERT OR IGNORE INTO SchemaMigrations (Version, AppliedAtUtc, Description)
            VALUES (2, datetime('now'), 'P4 FTS5 search index and static symbol reference graph');
            """;
        await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);

        // Schema v3: additive navigation columns on ComparisonResults for direct history side-by-side diff
        var existingCols = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        await using (var infoCmd = conn.CreateCommand())
        {
            infoCmd.CommandText = "PRAGMA table_info(ComparisonResults);";
            await using var r = await infoCmd.ExecuteReaderAsync(ct).ConfigureAwait(false);
            while (await r.ReadAsync(ct).ConfigureAwait(false))
                existingCols.Add(r.GetString(1));
        }

        var v3Columns = new (string Name, string SqlType)[]
        {
            ("RelativePathA", "TEXT"),
            ("RelativePathB", "TEXT"),
            ("ModulePathA", "TEXT"),
            ("ModulePathB", "TEXT"),
            ("TokenA", "INTEGER"),
            ("TokenB", "INTEGER"),
            ("MethodSignatureKey", "TEXT"),
            ("AnalysisStatus", "TEXT")
        };

        foreach (var (colName, sqlType) in v3Columns)
        {
            if (existingCols.Contains(colName)) continue;
            await using var alterCmd = conn.CreateCommand();
            alterCmd.CommandText = $"ALTER TABLE ComparisonResults ADD COLUMN {colName} {sqlType};";
            await alterCmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }

        await using (var migCmd = conn.CreateCommand())
        {
            migCmd.CommandText = """
                INSERT OR IGNORE INTO SchemaMigrations (Version, AppliedAtUtc, Description)
                VALUES (3, datetime('now'), 'P7 ComparisonResults navigation columns for direct history side-by-side diff');
                """;
            await migCmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }
    }

    private void RecoverCorruptDatabase()
    {
        SqliteConnection.ClearAllPools();
        var stamp = DateTime.UtcNow.ToString("yyyyMMddHHmmss");
        foreach (var suffix in new[] { "", "-wal", "-shm" })
        {
            var src = _dbPath + suffix;
            if (!File.Exists(src)) continue;
            try
            {
                if (suffix == "")
                    File.Move(src, $"{_dbPath}.corrupt.{stamp}", overwrite: true);
                else
                    File.Delete(src);
            }
            catch
            {
                try { File.Delete(src); } catch { }
            }
        }
    }

    // ================= IAnalysisCacheStore =================

    public async Task<string?> TryGetFileHashAsync(
        string filePath, long fileSize, long lastModifiedTicks, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
            await using var cmd = conn.CreateCommand();
            cmd.CommandText = """
                SELECT Sha256 FROM FileHashCache
                WHERE FilePath = $p AND FileSize = $s AND LastModifiedTicks = $m
                LIMIT 1;
                """;
            cmd.Parameters.AddWithValue("$p", filePath);
            cmd.Parameters.AddWithValue("$s", fileSize);
            cmd.Parameters.AddWithValue("$m", lastModifiedTicks);
            return (await cmd.ExecuteScalarAsync(cancellationToken).ConfigureAwait(false)) as string;
        }
        catch (SqliteException ex) when (ex.SqliteErrorCode is 11 or 26)
        {
            await HandleRuntimeCorruptionAsync(cancellationToken).ConfigureAwait(false);
            return null;
        }
    }

    public async Task SaveFileHashAsync(
        string filePath, long fileSize, long lastModifiedTicks, string sha256, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        await _writeLock.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
            await using var cmd = conn.CreateCommand();
            cmd.CommandText = """
                INSERT OR REPLACE INTO FileHashCache (FilePath, FileSize, LastModifiedTicks, Sha256, UpdatedAtUtc)
                VALUES ($p, $s, $m, $h, $t);
                """;
            cmd.Parameters.AddWithValue("$p", filePath);
            cmd.Parameters.AddWithValue("$s", fileSize);
            cmd.Parameters.AddWithValue("$m", lastModifiedTicks);
            cmd.Parameters.AddWithValue("$h", sha256);
            cmd.Parameters.AddWithValue("$t", DateTimeOffset.UtcNow.ToString("O"));
            await cmd.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
        }
        finally { _writeLock.Release(); }
    }

    public async Task<AssemblyModel?> TryGetAssemblyAsync(
        string fileHash, string engineVersion, string analysisVersion, string optionsHash, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
            await using var cmd = conn.CreateCommand();
            cmd.CommandText = """
                SELECT PayloadGzip FROM AssemblyCache
                WHERE FileHash = $h AND EngineVersion = $e AND AnalysisVersion = $a AND OptionsHash = $o
                LIMIT 1;
                """;
            cmd.Parameters.AddWithValue("$h", fileHash);
            cmd.Parameters.AddWithValue("$e", engineVersion);
            cmd.Parameters.AddWithValue("$a", analysisVersion);
            cmd.Parameters.AddWithValue("$o", optionsHash);

            var raw = await cmd.ExecuteScalarAsync(cancellationToken).ConfigureAwait(false);
            if (raw is not byte[] gzBytes)
                return null;

            var model = DecompressModel(gzBytes);
            if (model is not null)
                await TouchAssemblyAccessTimeAsync(fileHash, engineVersion, analysisVersion, optionsHash, cancellationToken).ConfigureAwait(false);
            return model;
        }
        catch (SqliteException ex) when (ex.SqliteErrorCode is 11 or 26)
        {
            await HandleRuntimeCorruptionAsync(cancellationToken).ConfigureAwait(false);
            return null;
        }
        catch { return null; }
    }

    public async Task SaveAssemblyAsync(
        AssemblyModel assembly, string engineVersion, string analysisVersion, string optionsHash, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        var gzBytes = CompressModel(assembly);
        var now = DateTimeOffset.UtcNow.ToString("O");

        await _writeLock.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
            await using var cmd = conn.CreateCommand();
            cmd.CommandText = """
                INSERT OR REPLACE INTO AssemblyCache
                    (FileHash, EngineVersion, AnalysisVersion, OptionsHash, AssemblyName, PayloadGzip, PayloadBytes, CreatedAtUtc, LastAccessedAtUtc)
                VALUES ($h, $e, $a, $o, $n, $b, $len, $now, $now);
                """;
            cmd.Parameters.AddWithValue("$h", assembly.FileHash);
            cmd.Parameters.AddWithValue("$e", engineVersion);
            cmd.Parameters.AddWithValue("$a", analysisVersion);
            cmd.Parameters.AddWithValue("$o", optionsHash);
            cmd.Parameters.AddWithValue("$n", assembly.Name);
            cmd.Parameters.AddWithValue("$b", gzBytes);
            cmd.Parameters.AddWithValue("$len", gzBytes.Length);
            cmd.Parameters.AddWithValue("$now", now);
            await cmd.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
        }
        finally { _writeLock.Release(); }

        if (GetTotalDatabaseSizeBytes() > (long)_cacheMaxSizeMb * 1024L * 1024L)
            await EnforceQuotaAsync(cancellationToken).ConfigureAwait(false);
    }

    public async Task SaveComparisonSessionAsync(ComparisonReportModel report, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        await _writeLock.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
            await using var tx = (SqliteTransaction)await conn.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);

            await using (var sCmd = conn.CreateCommand())
            {
                sCmd.Transaction = tx;
                sCmd.CommandText = """
                    INSERT OR REPLACE INTO ComparisonSessions
                        (SessionId, SourceAPath, SourceBPath, EngineVersion, AnalysisVersion, SummaryJson, ExitCode, CreatedAtUtc)
                    VALUES ($id, $a, $b, $ev, $av, $sum, $code, $t);
                    """;
                sCmd.Parameters.AddWithValue("$id", report.SessionId);
                sCmd.Parameters.AddWithValue("$a", report.SourceA.Path);
                sCmd.Parameters.AddWithValue("$b", report.SourceB.Path);
                sCmd.Parameters.AddWithValue("$ev", report.EngineVersion);
                sCmd.Parameters.AddWithValue("$av", report.AnalysisVersion);
                sCmd.Parameters.AddWithValue("$sum", JsonSerializer.Serialize(report.Summary, JsonOpts));
                sCmd.Parameters.AddWithValue("$code", report.ExitCode);
                sCmd.Parameters.AddWithValue("$t", report.CreatedAtUtc.ToString("O"));
                await sCmd.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
            }

            await using (var rCmd = conn.CreateCommand())
            {
                rCmd.Transaction = tx;
                rCmd.CommandText = """
                    INSERT INTO ComparisonResults
                        (SessionId, DifferenceType, ChangeCategory, Confidence, AssemblyName, TypeFullName, MemberName, Description, OldValue, NewValue,
                         RelativePathA, RelativePathB, ModulePathA, ModulePathB, TokenA, TokenB, MethodSignatureKey, AnalysisStatus)
                    VALUES ($sid, $dt, $cc, $cf, $asm, $tp, $mb, $desc, $old, $new,
                            $rpa, $rpb, $mpa, $mpb, $ta, $tb, $sig, $st);
                    """;
                var pSid = rCmd.Parameters.Add("$sid", SqliteType.Text);
                var pDt = rCmd.Parameters.Add("$dt", SqliteType.Text);
                var pCc = rCmd.Parameters.Add("$cc", SqliteType.Text);
                var pCf = rCmd.Parameters.Add("$cf", SqliteType.Text);
                var pAsm = rCmd.Parameters.Add("$asm", SqliteType.Text);
                var pTp = rCmd.Parameters.Add("$tp", SqliteType.Text);
                var pMb = rCmd.Parameters.Add("$mb", SqliteType.Text);
                var pDesc = rCmd.Parameters.Add("$desc", SqliteType.Text);
                var pOld = rCmd.Parameters.Add("$old", SqliteType.Text);
                var pNew = rCmd.Parameters.Add("$new", SqliteType.Text);
                var pRpa = rCmd.Parameters.Add("$rpa", SqliteType.Text);
                var pRpb = rCmd.Parameters.Add("$rpb", SqliteType.Text);
                var pMpa = rCmd.Parameters.Add("$mpa", SqliteType.Text);
                var pMpb = rCmd.Parameters.Add("$mpb", SqliteType.Text);
                var pTa = rCmd.Parameters.Add("$ta", SqliteType.Integer);
                var pTb = rCmd.Parameters.Add("$tb", SqliteType.Integer);
                var pSig = rCmd.Parameters.Add("$sig", SqliteType.Text);
                var pSt = rCmd.Parameters.Add("$st", SqliteType.Text);

                pSid.Value = report.SessionId;
                foreach (var asm in report.Assemblies)
                {
                    foreach (var d in asm.Differences)
                    {
                        pDt.Value = d.DifferenceType.ToString();
                        pCc.Value = d.ChangeCategory.ToString();
                        pCf.Value = d.Confidence.ToString();
                        pAsm.Value = d.AssemblyName;
                        pTp.Value = (object?)d.TypeFullName ?? DBNull.Value;
                        pMb.Value = (object?)d.MemberName ?? DBNull.Value;
                        pDesc.Value = d.ChangeDescription;
                        pOld.Value = (object?)d.OldValue ?? DBNull.Value;
                        pNew.Value = (object?)d.NewValue ?? DBNull.Value;
                        pRpa.Value = (object?)d.RelativePathA ?? DBNull.Value;
                        pRpb.Value = (object?)d.RelativePathB ?? DBNull.Value;
                        pMpa.Value = (object?)d.ModulePathA ?? DBNull.Value;
                        pMpb.Value = (object?)d.ModulePathB ?? DBNull.Value;
                        pTa.Value = d.TokenA.HasValue ? d.TokenA.Value : DBNull.Value;
                        pTb.Value = d.TokenB.HasValue ? d.TokenB.Value : DBNull.Value;
                        pSig.Value = (object?)d.MethodSignatureKey ?? DBNull.Value;
                        pSt.Value = d.AnalysisStatus.ToString();
                        await rCmd.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
                    }
                }
            }

            await tx.CommitAsync(cancellationToken).ConfigureAwait(false);
        }
        finally { _writeLock.Release(); }
    }

    public async Task<IReadOnlyList<ComparisonSessionSummary>> GetRecentComparisonSessionsAsync(
        int limit = 30, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        var list = new List<ComparisonSessionSummary>();
        await using var conn = new SqliteConnection(_connectionString);
        await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
        await using var cmd = conn.CreateCommand();
        cmd.CommandText = """
            SELECT SessionId, SourceAPath, SourceBPath, EngineVersion, AnalysisVersion, SummaryJson, ExitCode, CreatedAtUtc
            FROM ComparisonSessions
            ORDER BY CreatedAtUtc DESC
            LIMIT $lim;
            """;
        cmd.Parameters.AddWithValue("$lim", Math.Clamp(limit, 1, 200));

        await using var r = await cmd.ExecuteReaderAsync(cancellationToken).ConfigureAwait(false);
        while (await r.ReadAsync(cancellationToken).ConfigureAwait(false))
        {
            var sum = JsonSerializer.Deserialize<ComparisonSummary>(r.GetString(5), JsonOpts)
                ?? new ComparisonSummary(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, TimeSpan.Zero, TimeSpan.Zero, TimeSpan.Zero);
            var created = DateTimeOffset.TryParse(r.GetString(7), out var dt) ? dt : DateTimeOffset.UtcNow;
            list.Add(new ComparisonSessionSummary(
                r.GetString(0), r.GetString(1), r.GetString(2), r.GetString(3), r.GetString(4), r.GetInt32(6), created, sum));
        }
        return list;
    }

    public async Task<(ComparisonSessionSummary? Session, IReadOnlyList<DifferenceModel> Differences)> LoadComparisonSessionResultsAsync(
        string sessionId, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        await using var conn = new SqliteConnection(_connectionString);
        await conn.OpenAsync(cancellationToken).ConfigureAwait(false);

        ComparisonSessionSummary? session = null;
        await using (var sCmd = conn.CreateCommand())
        {
            sCmd.CommandText = """
                SELECT SessionId, SourceAPath, SourceBPath, EngineVersion, AnalysisVersion, SummaryJson, ExitCode, CreatedAtUtc
                FROM ComparisonSessions WHERE SessionId = $id LIMIT 1;
                """;
            sCmd.Parameters.AddWithValue("$id", sessionId);
            await using var r = await sCmd.ExecuteReaderAsync(cancellationToken).ConfigureAwait(false);
            if (await r.ReadAsync(cancellationToken).ConfigureAwait(false))
            {
                var sum = JsonSerializer.Deserialize<ComparisonSummary>(r.GetString(5), JsonOpts)
                    ?? new ComparisonSummary(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, TimeSpan.Zero, TimeSpan.Zero, TimeSpan.Zero);
                var created = DateTimeOffset.TryParse(r.GetString(7), out var dt) ? dt : DateTimeOffset.UtcNow;
                session = new ComparisonSessionSummary(
                    r.GetString(0), r.GetString(1), r.GetString(2), r.GetString(3), r.GetString(4), r.GetInt32(6), created, sum);
            }
        }

        if (session is null) return (null, Array.Empty<DifferenceModel>());

        var diffs = new List<DifferenceModel>();
        await using (var rCmd = conn.CreateCommand())
        {
            rCmd.CommandText = """
                SELECT ResultId, DifferenceType, ChangeCategory, Confidence, AssemblyName, TypeFullName, MemberName, Description, OldValue, NewValue,
                       RelativePathA, RelativePathB, ModulePathA, ModulePathB, TokenA, TokenB, MethodSignatureKey, AnalysisStatus
                FROM ComparisonResults WHERE SessionId = $id ORDER BY ResultId;
                """;
            rCmd.Parameters.AddWithValue("$id", sessionId);
            await using var r = await rCmd.ExecuteReaderAsync(cancellationToken).ConfigureAwait(false);
            while (await r.ReadAsync(cancellationToken).ConfigureAwait(false))
            {
                Enum.TryParse<DifferenceType>(r.GetString(1), out var dt);
                Enum.TryParse<ChangeCategory>(r.GetString(2), out var cc);
                Enum.TryParse<AnalysisConfidence>(r.GetString(3), out var cf);
                var status = !r.IsDBNull(17) && Enum.TryParse<AnalysisStatus>(r.GetString(17), out var parsedStatus)
                    ? parsedStatus
                    : (dt == DifferenceType.Unknown ? AnalysisStatus.Unknown : AnalysisStatus.Completed);
                diffs.Add(new DifferenceModel(
                    $"hist-{r.GetInt64(0)}", dt, r.GetString(4),
                    r.IsDBNull(10) ? null : r.GetString(10),
                    r.IsDBNull(11) ? null : r.GetString(11),
                    r.IsDBNull(12) ? null : r.GetString(12),
                    r.IsDBNull(13) ? null : r.GetString(13),
                    r.IsDBNull(14) ? null : r.GetInt32(14),
                    r.IsDBNull(15) ? null : r.GetInt32(15),
                    r.IsDBNull(5) ? null : r.GetString(5),
                    r.IsDBNull(6) ? null : r.GetString(6),
                    r.IsDBNull(16) ? null : r.GetString(16),
                    cc, r.GetString(7),
                    r.IsDBNull(8) ? null : r.GetString(8),
                    r.IsDBNull(9) ? null : r.GetString(9),
                    cf, status));
            }
        }
        return (session, diffs);
    }

    // ================= ISearchIndexStore (P4 FTS5) =================

    public async Task<bool> IsIndexedAsync(string fileHash, string indexVersion, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        await using var conn = new SqliteConnection(_connectionString);
        await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
        await using var cmd = conn.CreateCommand();
        cmd.CommandText = "SELECT 1 FROM IndexedAssemblies WHERE FileHash = $h AND IndexVersion = $v LIMIT 1;";
        cmd.Parameters.AddWithValue("$h", fileHash);
        cmd.Parameters.AddWithValue("$v", indexVersion);
        return await cmd.ExecuteScalarAsync(cancellationToken).ConfigureAwait(false) is not null;
    }

    public async Task IndexAssemblyAsync(AssemblyIndexDocument document, string indexVersion, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        await _writeLock.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
            await using var tx = (SqliteTransaction)await conn.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);

            // Clean old entries for this file hash (handles version upgrade or forced reindex)
            await using (var del = conn.CreateCommand())
            {
                del.Transaction = tx;
                del.CommandText = """
                    DELETE FROM SearchIndex WHERE FileHash = $h;
                    DELETE FROM SymbolReferences WHERE FileHash = $h;
                    DELETE FROM IndexedAssemblies WHERE FileHash = $h;
                    """;
                del.Parameters.AddWithValue("$h", document.FileHash);
                await del.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
            }

            // Insert FTS5 symbols
            await using (var ins = conn.CreateCommand())
            {
                ins.Transaction = tx;
                ins.CommandText = """
                    INSERT INTO SearchIndex (FileHash, AssemblyName, ModuleFilePath, MetadataToken, IsType, EntityKind, DisplayName, ContainerName, BodyText)
                    VALUES ($fh, $an, $mp, $tk, $it, $ek, $dn, $cn, $bt);
                    """;
                var pFh = ins.Parameters.Add("$fh", SqliteType.Text);
                var pAn = ins.Parameters.Add("$an", SqliteType.Text);
                var pMp = ins.Parameters.Add("$mp", SqliteType.Text);
                var pTk = ins.Parameters.Add("$tk", SqliteType.Integer);
                var pIt = ins.Parameters.Add("$it", SqliteType.Integer);
                var pEk = ins.Parameters.Add("$ek", SqliteType.Text);
                var pDn = ins.Parameters.Add("$dn", SqliteType.Text);
                var pCn = ins.Parameters.Add("$cn", SqliteType.Text);
                var pBt = ins.Parameters.Add("$bt", SqliteType.Text);

                foreach (var s in document.Symbols)
                {
                    pFh.Value = s.FileHash;
                    pAn.Value = s.AssemblyName;
                    pMp.Value = s.ModuleFilePath;
                    pTk.Value = s.MetadataToken;
                    pIt.Value = s.IsType ? 1 : 0;
                    pEk.Value = s.Kind.ToString();
                    pDn.Value = s.DisplayName;
                    pCn.Value = s.ContainerName;
                    pBt.Value = s.BodyText;
                    await ins.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
                }
            }

            // Insert symbol reference edges
            await using (var rIns = conn.CreateCommand())
            {
                rIns.Transaction = tx;
                rIns.CommandText = """
                    INSERT INTO SymbolReferences
                        (FileHash, SourceAssemblyName, SourceModulePath, SourceMemberToken, SourceTypeFullName, SourceMemberName, TargetKey, ReferenceKind)
                    VALUES ($fh, $sa, $sp, $st, $stf, $sm, $tk, $rk);
                    """;
                var pFh = rIns.Parameters.Add("$fh", SqliteType.Text);
                var pSa = rIns.Parameters.Add("$sa", SqliteType.Text);
                var pSp = rIns.Parameters.Add("$sp", SqliteType.Text);
                var pSt = rIns.Parameters.Add("$st", SqliteType.Integer);
                var pStf = rIns.Parameters.Add("$stf", SqliteType.Text);
                var pSm = rIns.Parameters.Add("$sm", SqliteType.Text);
                var pTk = rIns.Parameters.Add("$tk", SqliteType.Text);
                var pRk = rIns.Parameters.Add("$rk", SqliteType.Text);

                foreach (var r in document.References)
                {
                    pFh.Value = r.FileHash;
                    pSa.Value = r.SourceAssemblyName;
                    pSp.Value = r.SourceModulePath;
                    pSt.Value = r.SourceMemberToken;
                    pStf.Value = r.SourceTypeFullName;
                    pSm.Value = r.SourceMemberName;
                    pTk.Value = r.TargetKey;
                    pRk.Value = r.Kind.ToString();
                    await rIns.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
                }
            }

            await using (var mark = conn.CreateCommand())
            {
                mark.Transaction = tx;
                mark.CommandText = """
                    INSERT OR REPLACE INTO IndexedAssemblies (FileHash, IndexVersion, AssemblyName, ModuleFilePath, IndexedAtUtc)
                    VALUES ($h, $v, $n, $p, $t);
                    """;
                mark.Parameters.AddWithValue("$h", document.FileHash);
                mark.Parameters.AddWithValue("$v", indexVersion);
                mark.Parameters.AddWithValue("$n", document.AssemblyName);
                mark.Parameters.AddWithValue("$p", document.ModuleFilePath);
                mark.Parameters.AddWithValue("$t", DateTimeOffset.UtcNow.ToString("O"));
                await mark.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
            }

            await tx.CommitAsync(cancellationToken).ConfigureAwait(false);
        }
        finally { _writeLock.Release(); }

        if (GetTotalDatabaseSizeBytes() > (long)_cacheMaxSizeMb * 1024L * 1024L)
            await EnforceQuotaAsync(cancellationToken).ConfigureAwait(false);
    }

    public async Task IndexDecompiledTextAsync(
        string fileHash, string assemblyName, string modulePath, int metadataToken,
        string displayName, string containerName, string decompiledCode,
        CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrWhiteSpace(decompiledCode)) return;
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        await _writeLock.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
            await using var del = conn.CreateCommand();
            del.CommandText = "DELETE FROM SearchIndex WHERE FileHash = $h AND MetadataToken = $t AND EntityKind = 'DecompiledCode';";
            del.Parameters.AddWithValue("$h", fileHash);
            del.Parameters.AddWithValue("$t", metadataToken);
            await del.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);

            await using var ins = conn.CreateCommand();
            ins.CommandText = """
                INSERT INTO SearchIndex (FileHash, AssemblyName, ModuleFilePath, MetadataToken, IsType, EntityKind, DisplayName, ContainerName, BodyText)
                VALUES ($fh, $an, $mp, $tk, 1, 'DecompiledCode', $dn, $cn, $bt);
                """;
            ins.Parameters.AddWithValue("$fh", fileHash);
            ins.Parameters.AddWithValue("$an", assemblyName);
            ins.Parameters.AddWithValue("$mp", modulePath);
            ins.Parameters.AddWithValue("$tk", metadataToken);
            ins.Parameters.AddWithValue("$dn", displayName);
            ins.Parameters.AddWithValue("$cn", containerName);
            ins.Parameters.AddWithValue("$bt", decompiledCode.Length > 200_000 ? decompiledCode[..200_000] : decompiledCode);
            await ins.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
        }
        finally { _writeLock.Release(); }
    }

    public async Task<IReadOnlyList<SearchHit>> SearchAsync(SearchQuery query, CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrWhiteSpace(query.Query)) return Array.Empty<SearchHit>();
        await InitializeAsync(cancellationToken).ConfigureAwait(false);

        var ftsExpr = BuildSafeFtsQuery(query.Query);
        var kindFilter = query.Kind == SearchEntityKind.All ? null : query.Kind.ToString();
        var results = new List<SearchHit>();

        await using var conn = new SqliteConnection(_connectionString);
        await conn.OpenAsync(cancellationToken).ConfigureAwait(false);

        try
        {
            await using var cmd = conn.CreateCommand();
            var sb = new StringBuilder("""
                SELECT AssemblyName, ModuleFilePath, MetadataToken, IsType, EntityKind, DisplayName, ContainerName,
                       snippet(SearchIndex, 8, '', '', '...', 12)
                FROM SearchIndex
                WHERE SearchIndex MATCH $q
                """);
            if (kindFilter is not null) sb.Append(" AND EntityKind = $k");
            if (!string.IsNullOrWhiteSpace(query.AssemblyFilter)) sb.Append(" AND AssemblyName = $a");
            sb.Append(" ORDER BY bm25(SearchIndex) LIMIT $lim;");

            cmd.CommandText = sb.ToString();
            cmd.Parameters.AddWithValue("$q", ftsExpr);
            if (kindFilter is not null) cmd.Parameters.AddWithValue("$k", kindFilter);
            if (!string.IsNullOrWhiteSpace(query.AssemblyFilter)) cmd.Parameters.AddWithValue("$a", query.AssemblyFilter);
            cmd.Parameters.AddWithValue("$lim", Math.Clamp(query.Limit, 1, 1000));

            await using var r = await cmd.ExecuteReaderAsync(cancellationToken).ConfigureAwait(false);
            while (await r.ReadAsync(cancellationToken).ConfigureAwait(false))
            {
                Enum.TryParse<SearchEntityKind>(r.GetString(4), out var kind);
                results.Add(new SearchHit(
                    r.GetString(0), r.GetString(1), r.GetInt32(2), r.GetInt32(3) == 1,
                    kind, r.GetString(5), r.GetString(6), r.IsDBNull(7) ? "" : r.GetString(7)));
            }
        }
        catch (SqliteException)
        {
            // Fallback to safe substring LIKE scan if FTS5 rejects an exotic query
            await using var fb = conn.CreateCommand();
            fb.CommandText = """
                SELECT AssemblyName, ModuleFilePath, MetadataToken, IsType, EntityKind, DisplayName, ContainerName, BodyText
                FROM SearchIndex
                WHERE (DisplayName LIKE $like OR BodyText LIKE $like)
                AND ($k IS NULL OR EntityKind = $k)
                AND ($a IS NULL OR AssemblyName = $a)
                LIMIT $lim;
                """;
            fb.Parameters.AddWithValue("$like", $"%{query.Query.Trim()}%");
            fb.Parameters.AddWithValue("$k", (object?)kindFilter ?? DBNull.Value);
            fb.Parameters.AddWithValue("$a", string.IsNullOrWhiteSpace(query.AssemblyFilter) ? DBNull.Value : query.AssemblyFilter);
            fb.Parameters.AddWithValue("$lim", Math.Clamp(query.Limit, 1, 1000));
            await using var r = await fb.ExecuteReaderAsync(cancellationToken).ConfigureAwait(false);
            while (await r.ReadAsync(cancellationToken).ConfigureAwait(false))
            {
                Enum.TryParse<SearchEntityKind>(r.GetString(4), out var kind);
                var body = r.IsDBNull(7) ? "" : r.GetString(7);
                results.Add(new SearchHit(
                    r.GetString(0), r.GetString(1), r.GetInt32(2), r.GetInt32(3) == 1,
                    kind, r.GetString(5), r.GetString(6), body.Length > 120 ? body[..120] + "..." : body));
            }
        }

        return results;
    }

    public async Task<ReferenceAnalysisResult> FindReferencesAsync(string targetKey, CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        var incoming = new List<SymbolReferenceHit>();
        var outgoing = new List<SymbolReferenceHit>();
        var impls = new List<SymbolReferenceHit>();

        var needle = targetKey.Trim();
        await using var conn = new SqliteConnection(_connectionString);
        await conn.OpenAsync(cancellationToken).ConfigureAwait(false);

        // Incoming + Implementations/Overrides targeting this symbol
        await using (var cmd = conn.CreateCommand())
        {
            cmd.CommandText = """
                SELECT SourceAssemblyName, SourceModulePath, SourceMemberToken, SourceTypeFullName, SourceMemberName, TargetKey, ReferenceKind
                FROM SymbolReferences
                WHERE TargetKey = $exact OR TargetKey LIKE $pat
                LIMIT 500;
                """;
            cmd.Parameters.AddWithValue("$exact", needle);
            cmd.Parameters.AddWithValue("$pat", $"%{needle}%");

            await using var r = await cmd.ExecuteReaderAsync(cancellationToken).ConfigureAwait(false);
            while (await r.ReadAsync(cancellationToken).ConfigureAwait(false))
            {
                Enum.TryParse<ReferenceKind>(r.GetString(6), out var rk);
                var hit = new SymbolReferenceHit(
                    r.GetString(0), r.GetString(1), r.GetInt32(2),
                    r.GetString(3), r.GetString(4), r.GetString(5), rk);
                if (rk is ReferenceKind.InterfaceImplementation or ReferenceKind.MethodOverride)
                    impls.Add(hit);
                else
                    incoming.Add(hit);
            }
        }

        // Outgoing references originating from this member/type
        await using (var cmd = conn.CreateCommand())
        {
            cmd.CommandText = """
                SELECT SourceAssemblyName, SourceModulePath, SourceMemberToken, SourceTypeFullName, SourceMemberName, TargetKey, ReferenceKind
                FROM SymbolReferences
                WHERE (SourceTypeFullName || '::' || SourceMemberName) = $exact
                   OR SourceTypeFullName = $exact
                   OR SourceMemberName = $exact
                LIMIT 500;
                """;
            cmd.Parameters.AddWithValue("$exact", needle);

            await using var r = await cmd.ExecuteReaderAsync(cancellationToken).ConfigureAwait(false);
            while (await r.ReadAsync(cancellationToken).ConfigureAwait(false))
            {
                Enum.TryParse<ReferenceKind>(r.GetString(6), out var rk);
                outgoing.Add(new SymbolReferenceHit(
                    r.GetString(0), r.GetString(1), r.GetInt32(2),
                    r.GetString(3), r.GetString(4), r.GetString(5), rk));
            }
        }

        return new ReferenceAnalysisResult(needle, incoming, outgoing, impls);
    }

    public Task<int> EnforceQuotaAsync(CancellationToken cancellationToken = default)
        => EnforceQuotaBytesAsync((long)_cacheMaxSizeMb * 1024L * 1024L, cancellationToken);

    public async Task<int> EnforceQuotaBytesAsync(long maxBytes, CancellationToken cancellationToken = default)
    {
        if (maxBytes <= 0) return 0;
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        if (GetTotalDatabaseSizeBytes() <= maxBytes)
            return 0;

        await _writeLock.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            if (GetTotalDatabaseSizeBytes() <= maxBytes)
                return 0;

            int totalDeleted = 0;
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);

            await ReclaimDiskSpaceAsync(conn, cancellationToken).ConfigureAwait(false);
            if (GetTotalDatabaseSizeBytes() <= maxBytes)
                return 0;

            for (int round = 0; round < 64; round++)
            {
                cancellationToken.ThrowIfCancellationRequested();
                long currentBytes = GetTotalDatabaseSizeBytes();
                if (currentBytes <= maxBytes)
                    break;

                long targetBytesToFree = currentBytes - maxBytes;
                int deleted = await DeleteOldestBatchAsync(conn, targetBytesToFree, cancellationToken).ConfigureAwait(false);
                if (deleted == 0)
                    break;

                totalDeleted += deleted;
                await ReclaimDiskSpaceAsync(conn, cancellationToken).ConfigureAwait(false);
                if (GetTotalDatabaseSizeBytes() <= maxBytes)
                    break;
            }

            if (totalDeleted > 0)
                _logger?.LogInformation("Evicted {Count} cache entries to enforce {MaxBytes} byte quota at {DbPath}", totalDeleted, maxBytes, _dbPath);

            return totalDeleted;
        }
        finally
        {
            _writeLock.Release();
        }
    }

    public async Task<CacheStats> GetStatsAsync(CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        long size = GetTotalDatabaseSizeBytes();
        await using var conn = new SqliteConnection(_connectionString);
        await conn.OpenAsync(cancellationToken).ConfigureAwait(false);

        int fhCount = await ScalarCountAsync(conn, "SELECT COUNT(*) FROM FileHashCache;", cancellationToken).ConfigureAwait(false);
        int asmCount = await ScalarCountAsync(conn, "SELECT COUNT(*) FROM AssemblyCache;", cancellationToken).ConfigureAwait(false);
        int sesCount = await ScalarCountAsync(conn, "SELECT COUNT(*) FROM ComparisonSessions;", cancellationToken).ConfigureAwait(false);

        return new CacheStats(_dbPath, size, fhCount, asmCount, sesCount, _cacheMaxSizeMb);
    }

    public async Task ClearAllAsync(CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        await _writeLock.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await using var conn = new SqliteConnection(_connectionString);
            await conn.OpenAsync(cancellationToken).ConfigureAwait(false);
            await using var cmd = conn.CreateCommand();
            cmd.CommandText = """
                DELETE FROM FileHashCache;
                DELETE FROM AssemblyCache;
                DELETE FROM ComparisonResults;
                DELETE FROM ComparisonSessions;
                DELETE FROM IndexedAssemblies;
                DELETE FROM SymbolReferences;
                DELETE FROM SearchIndex;
                PRAGMA auto_vacuum = INCREMENTAL;
                VACUUM;
                PRAGMA wal_checkpoint(TRUNCATE);
                """;
            await cmd.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
        }
        finally { _writeLock.Release(); }
    }

    private long GetTotalDatabaseSizeBytes()
    {
        long total = 0;
        foreach (var suffix in new[] { "", "-wal", "-shm" })
        {
            var path = _dbPath + suffix;
            try
            {
                if (File.Exists(path))
                    total += new FileInfo(path).Length;
            }
            catch
            {
                // Ignore transient file access races while sizing
            }
        }
        return total;
    }

    private async Task TouchAssemblyAccessTimeAsync(
        string fileHash, string engineVersion, string analysisVersion, string optionsHash, CancellationToken ct)
    {
        try
        {
            await _writeLock.WaitAsync(ct).ConfigureAwait(false);
            try
            {
                await using var conn = new SqliteConnection(_connectionString);
                await conn.OpenAsync(ct).ConfigureAwait(false);
                await using var cmd = conn.CreateCommand();
                cmd.CommandText = """
                    UPDATE AssemblyCache
                    SET LastAccessedAtUtc = $now
                    WHERE FileHash = $h AND EngineVersion = $e AND AnalysisVersion = $a AND OptionsHash = $o;
                    """;
                cmd.Parameters.AddWithValue("$now", DateTimeOffset.UtcNow.ToString("O"));
                cmd.Parameters.AddWithValue("$h", fileHash);
                cmd.Parameters.AddWithValue("$e", engineVersion);
                cmd.Parameters.AddWithValue("$a", analysisVersion);
                cmd.Parameters.AddWithValue("$o", optionsHash);
                await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
            }
            finally
            {
                _writeLock.Release();
            }
        }
        catch
        {
            // Updating LRU timestamp must never break a cache hit read
        }
    }

    private static async Task<int> DeleteOldestBatchAsync(SqliteConnection conn, long targetBytesToFree, CancellationToken ct)
    {
        // 1. Prefer evicting least recently accessed AssemblyCache blobs first,
        //    collecting just enough oldest entries to cover targetBytesToFree (min 1)
        //    so hot recently-accessed entries are preserved.
        var rowIdsToDelete = new List<long>();
        long accumulatedBytes = 0;
        await using (var sel = conn.CreateCommand())
        {
            sel.CommandText = """
                SELECT rowid, PayloadBytes FROM AssemblyCache
                ORDER BY LastAccessedAtUtc ASC
                LIMIT 50;
                """;
            await using var r = await sel.ExecuteReaderAsync(ct).ConfigureAwait(false);
            while (await r.ReadAsync(ct).ConfigureAwait(false))
            {
                rowIdsToDelete.Add(r.GetInt64(0));
                accumulatedBytes += Math.Max(0L, r.GetInt64(1));
                if (accumulatedBytes >= targetBytesToFree)
                    break;
            }
        }

        if (rowIdsToDelete.Count > 0)
        {
            await using var cmd = conn.CreateCommand();
            var idParams = new List<string>(rowIdsToDelete.Count);
            for (int i = 0; i < rowIdsToDelete.Count; i++)
            {
                var pName = $"$r{i}";
                idParams.Add(pName);
                cmd.Parameters.AddWithValue(pName, rowIdsToDelete[i]);
            }
            cmd.CommandText = $"DELETE FROM AssemblyCache WHERE rowid IN ({string.Join(", ", idParams)});";
            int n = await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
            if (n > 0) return n;
        }

        // 2. Next evict oldest FileHashCache entries
        await using (var cmd = conn.CreateCommand())
        {
            cmd.CommandText = """
                DELETE FROM FileHashCache
                WHERE rowid IN (
                    SELECT rowid FROM FileHashCache
                    ORDER BY UpdatedAtUtc ASC
                    LIMIT 50
                );
                """;
            int n = await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
            if (n > 0) return n;
        }

        // 3. Next evict oldest IndexedAssemblies and their FTS5/reference rows
        var hashesToDrop = new List<string>();
        await using (var sel = conn.CreateCommand())
        {
            sel.CommandText = """
                SELECT FileHash FROM IndexedAssemblies
                ORDER BY IndexedAtUtc ASC
                LIMIT 5;
                """;
            await using var r = await sel.ExecuteReaderAsync(ct).ConfigureAwait(false);
            while (await r.ReadAsync(ct).ConfigureAwait(false))
                hashesToDrop.Add(r.GetString(0));
        }

        if (hashesToDrop.Count > 0)
        {
            await using var tx = (SqliteTransaction)await conn.BeginTransactionAsync(ct).ConfigureAwait(false);
            foreach (var h in hashesToDrop)
            {
                await using var del = conn.CreateCommand();
                del.Transaction = tx;
                del.CommandText = """
                    DELETE FROM SearchIndex WHERE FileHash = $h;
                    DELETE FROM SymbolReferences WHERE FileHash = $h;
                    DELETE FROM IndexedAssemblies WHERE FileHash = $h;
                    """;
                del.Parameters.AddWithValue("$h", h);
                await del.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
            }
            await tx.CommitAsync(ct).ConfigureAwait(false);
            return hashesToDrop.Count;
        }

        // 4. Finally evict oldest ComparisonSessions (cascades ComparisonResults)
        await using (var cmd = conn.CreateCommand())
        {
            cmd.CommandText = """
                DELETE FROM ComparisonSessions
                WHERE SessionId IN (
                    SELECT SessionId FROM ComparisonSessions
                    ORDER BY CreatedAtUtc ASC
                    LIMIT 5
                );
                """;
            return await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
        }
    }

    private static async Task ReclaimDiskSpaceAsync(SqliteConnection conn, CancellationToken ct)
    {
        int autoVacuum;
        await using (var avCmd = conn.CreateCommand())
        {
            avCmd.CommandText = "PRAGMA auto_vacuum;";
            autoVacuum = Convert.ToInt32(await avCmd.ExecuteScalarAsync(ct).ConfigureAwait(false));
        }

        await using var cmd = conn.CreateCommand();
        if (autoVacuum == 2)
        {
            cmd.CommandText = "PRAGMA incremental_vacuum; PRAGMA wal_checkpoint(TRUNCATE);";
        }
        else if (autoVacuum == 0)
        {
            cmd.CommandText = "PRAGMA auto_vacuum = INCREMENTAL; VACUUM; PRAGMA wal_checkpoint(TRUNCATE);";
        }
        else
        {
            cmd.CommandText = "PRAGMA wal_checkpoint(TRUNCATE);";
        }
        await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
    }

    private static string BuildSafeFtsQuery(string raw)
    {
        var tokens = raw.Split([' ', '\t', '\r', '\n'], StringSplitOptions.RemoveEmptyEntries);
        if (tokens.Length == 0) return "\"\"";
        var sb = new StringBuilder();
        foreach (var tok in tokens)
        {
            var escaped = tok.Replace("\"", "\"\"");
            if (sb.Length > 0) sb.Append(" AND ");
            sb.Append('"').Append(escaped).Append("\"*");
        }
        return sb.ToString();
    }

    private async Task HandleRuntimeCorruptionAsync(CancellationToken ct)
    {
        await _writeLock.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            _initialized = false;
            RecoverCorruptDatabase();
            await InitializeSchemaCoreAsync(ct).ConfigureAwait(false);
            _initialized = true;
        }
        finally { _writeLock.Release(); }
    }

    private static async Task<int> ScalarCountAsync(SqliteConnection conn, string sql, CancellationToken ct)
    {
        await using var cmd = conn.CreateCommand();
        cmd.CommandText = sql;
        return Convert.ToInt32(await cmd.ExecuteScalarAsync(ct).ConfigureAwait(false));
    }

    private static byte[] CompressModel(AssemblyModel model)
    {
        using var ms = new MemoryStream();
        using (var gz = new GZipStream(ms, CompressionLevel.Fastest, leaveOpen: true))
            JsonSerializer.Serialize(gz, model, JsonOpts);
        return ms.ToArray();
    }

    private static AssemblyModel? DecompressModel(byte[] bytes)
    {
        using var ms = new MemoryStream(bytes, writable: false);
        using var gz = new GZipStream(ms, CompressionMode.Decompress);
        return JsonSerializer.Deserialize<AssemblyModel>(gz, JsonOpts);
    }

    public ValueTask DisposeAsync()
    {
        _writeLock.Dispose();
        SqliteConnection.ClearAllPools();
        return ValueTask.CompletedTask;
    }
}
