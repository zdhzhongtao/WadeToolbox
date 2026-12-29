using System.IO.Compression;
using System.Text.Json;
using Microsoft.Data.Sqlite;
using Microsoft.Extensions.Logging;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Storage;

/// <summary>
/// SQLite WAL-backed versioned cache and comparison session store.
/// Features:
/// - Versioned 4-tuple cache key (FileHash + EngineVersion + AnalysisVersion + OptionsHash)
/// - SchemaMigrations table
/// - Automatic corruption detection (PRAGMA quick_check) with backup & clean rebuild
/// - Serialized writer gate to eliminate SQLITE_BUSY under parallel analysis
/// </summary>
public sealed class SqliteAnalysisCacheStore : IAnalysisCacheStore
{
    private const int CurrentSchemaVersion = 1;
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        WriteIndented = false
    };

    private readonly string _dbPath;
    private readonly string _connectionString;
    private readonly ILogger<SqliteAnalysisCacheStore>? _logger;
    private readonly SemaphoreSlim _writeLock = new(1, 1);
    private bool _initialized;

    public SqliteAnalysisCacheStore(string? databasePath = null, ILogger<SqliteAnalysisCacheStore>? logger = null)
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
    }

    public string DatabasePath => _dbPath;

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
            catch (SqliteException ex) when (ex.SqliteErrorCode is 11 or 26) // SQLITE_CORRUPT / SQLITE_NOTADB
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

        // Quick integrity check on existing DB
        await using (var chk = conn.CreateCommand())
        {
            chk.CommandText = "PRAGMA quick_check(1);";
            var res = (await chk.ExecuteScalarAsync(ct).ConfigureAwait(false))?.ToString();
            if (!string.Equals(res, "ok", StringComparison.OrdinalIgnoreCase))
                throw new SqliteException($"PRAGMA quick_check failed: {res}", 11);
        }

        await using var cmd = conn.CreateCommand();
        cmd.CommandText = """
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
                NewValue            TEXT
            );
            CREATE INDEX IF NOT EXISTS IX_CompResults_Session ON ComparisonResults(SessionId, DifferenceType, ChangeCategory);

            INSERT OR IGNORE INTO SchemaMigrations (Version, AppliedAtUtc, Description)
            VALUES (1, datetime('now'), 'Initial P2/P3 WAL cache and comparison session schema');
            """;
        await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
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
        finally
        {
            _writeLock.Release();
        }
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
            if (raw is not byte[] gzBytes) return null;
            return DecompressModel(gzBytes);
        }
        catch (SqliteException ex) when (ex.SqliteErrorCode is 11 or 26)
        {
            await HandleRuntimeCorruptionAsync(cancellationToken).ConfigureAwait(false);
            return null;
        }
        catch
        {
            // Deserialization mismatch across versions => cache miss
            return null;
        }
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
        finally
        {
            _writeLock.Release();
        }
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
                        (SessionId, DifferenceType, ChangeCategory, Confidence, AssemblyName, TypeFullName, MemberName, Description, OldValue, NewValue)
                    VALUES ($sid, $dt, $cc, $cf, $asm, $tp, $mb, $desc, $old, $new);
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
                        await rCmd.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
                    }
                }
            }

            await tx.CommitAsync(cancellationToken).ConfigureAwait(false);
        }
        finally
        {
            _writeLock.Release();
        }
    }

    public async Task<CacheStats> GetStatsAsync(CancellationToken cancellationToken = default)
    {
        await InitializeAsync(cancellationToken).ConfigureAwait(false);
        long size = File.Exists(_dbPath) ? new FileInfo(_dbPath).Length : 0;
        await using var conn = new SqliteConnection(_connectionString);
        await conn.OpenAsync(cancellationToken).ConfigureAwait(false);

        int fhCount = await ScalarCountAsync(conn, "SELECT COUNT(*) FROM FileHashCache;", cancellationToken).ConfigureAwait(false);
        int asmCount = await ScalarCountAsync(conn, "SELECT COUNT(*) FROM AssemblyCache;", cancellationToken).ConfigureAwait(false);
        int sesCount = await ScalarCountAsync(conn, "SELECT COUNT(*) FROM ComparisonSessions;", cancellationToken).ConfigureAwait(false);

        return new CacheStats(_dbPath, size, fhCount, asmCount, sesCount);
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
                VACUUM;
                """;
            await cmd.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
        }
        finally
        {
            _writeLock.Release();
        }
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
        finally
        {
            _writeLock.Release();
        }
    }

    private static async Task<int> ScalarCountAsync(SqliteConnection conn, string sql, CancellationToken ct)
    {
        await using var cmd = conn.CreateCommand();
        cmd.CommandText = sql;
        var val = await cmd.ExecuteScalarAsync(ct).ConfigureAwait(false);
        return Convert.ToInt32(val);
    }

    private static byte[] CompressModel(AssemblyModel model)
    {
        using var ms = new MemoryStream();
        using (var gz = new GZipStream(ms, CompressionLevel.Fastest, leaveOpen: true))
        {
            JsonSerializer.Serialize(gz, model, JsonOpts);
        }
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

    public static int SchemaVersion => CurrentSchemaVersion;
}
