using System.IO.Compression;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Archives;

/// <summary>
/// Hardened archive extractor for ZIP / NUPKG / Dataverse Solution ZIPs.
/// Protects against ZIP Slip, symlinks, ZIP Bomb (untrusted declared length / compression ratio),
/// nesting depth bombs, and entry count floods.
/// </summary>
public sealed class SafeArchiveExtractor : ISafeArchiveExtractor
{
    private const int StreamBufferSize = 81_920;
    private const long RatioCheckMinBytes = 1024 * 1024; // Only enforce ratio check above 1 MB to avoid small text JSON/XML false positives
    private const uint UnixFileTypeMask = 0xF000;
    private const uint UnixSymlinkMode = 0xA000;

    private static readonly HashSet<string> AssemblyExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".dll", ".exe", ".netmodule"
    };

    private static readonly HashSet<string> NestedArchiveExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".zip", ".nupkg", ".snupkg"
    };

    public static string GetTempBaseDirectory()
        => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "NetPeek", "Temp");

    /// <summary>
    /// Cleans up orphaned extraction workspaces older than 24 hours on application startup.
    /// </summary>
    public static void SweepOrphanedWorkspaces()
    {
        var baseDir = GetTempBaseDirectory();
        if (!Directory.Exists(baseDir)) return;
        var cutoff = DateTime.UtcNow.AddHours(-24);
        foreach (var dir in Directory.EnumerateDirectories(baseDir, "session_*"))
        {
            try
            {
                if (Directory.GetCreationTimeUtc(dir) < cutoff)
                    Directory.Delete(dir, recursive: true);
            }
            catch
            {
                // Ignore in-use session directories
            }
        }
    }

    public Task<ArchiveExtractionResult> ExtractAssembliesAsync(
        string archivePath,
        ArchiveSecurityOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        options ??= new ArchiveSecurityOptions();
        return Task.Run(() => ExtractCore(archivePath, options, cancellationToken), cancellationToken);
    }

    private ArchiveExtractionResult ExtractCore(string archivePath, ArchiveSecurityOptions opts, CancellationToken ct)
    {
        var sessionDir = Path.Combine(GetTempBaseDirectory(), "session_" + Guid.NewGuid().ToString("N")[..12]);
        Directory.CreateDirectory(sessionDir);

        var entries = new List<ExtractedEntryInfo>();
        var failures = new List<ComparisonFailure>();
        var state = new ExtractionState();

        try
        {
            using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeoutCts.CancelAfter(opts.PerArchiveTimeout);

            ExtractArchiveRecursive(
                archivePath,
                virtualPrefix: "",
                outputRoot: sessionDir,
                depth: 0,
                opts,
                state,
                entries,
                failures,
                timeoutCts.Token);
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            state.HadUnknownLimitHit = true;
            failures.Add(new ComparisonFailure("Archive", Path.GetFileName(archivePath), archivePath, "ArchiveTimeout",
                $"Archive extraction exceeded timeout of {opts.PerArchiveTimeout.TotalSeconds:F0}s.", true));
        }
        catch (OperationCanceledException)
        {
            TryDeleteDir(sessionDir);
            throw;
        }
        catch (Exception ex)
        {
            state.HadUnknownLimitHit = true;
            failures.Add(new ComparisonFailure("Archive", Path.GetFileName(archivePath), archivePath, "ArchiveCorrupt",
                $"Failed to open archive: {ex.Message}", false));
        }

        return new ArchiveExtractionResult(sessionDir, entries, failures, state.HadUnknownLimitHit);
    }

    private sealed class ExtractionState
    {
        public long TotalExtractedBytes;
        public int TotalEntriesVisited;
        public bool HadUnknownLimitHit;
    }

    private static void ExtractArchiveRecursive(
        string archivePath,
        string virtualPrefix,
        string outputRoot,
        int depth,
        ArchiveSecurityOptions opts,
        ExtractionState state,
        List<ExtractedEntryInfo> extractedEntries,
        List<ComparisonFailure> failures,
        CancellationToken ct)
    {
        var rootFull = Path.GetFullPath(outputRoot);
        if (!rootFull.EndsWith(Path.DirectorySeparatorChar))
            rootFull += Path.DirectorySeparatorChar;

        using var fs = new FileStream(archivePath, FileMode.Open, FileAccess.Read, FileShare.Read);
        using var zip = new ZipArchive(fs, ZipArchiveMode.Read, leaveOpen: false);

        foreach (var entry in zip.Entries)
        {
            ct.ThrowIfCancellationRequested();

            // Skip directory entries
            if (string.IsNullOrEmpty(entry.Name)) continue;

            state.TotalEntriesVisited++;
            if (state.TotalEntriesVisited > opts.MaxEntryCount)
            {
                state.HadUnknownLimitHit = true;
                failures.Add(new ComparisonFailure("Archive", entry.FullName, archivePath, "MaxEntryCountExceeded",
                    $"Archive entry count exceeded limit of {opts.MaxEntryCount}.", false));
                return;
            }

            // 1. Reject Unix symlinks
            uint unixMode = ((uint)entry.ExternalAttributes >> 16) & UnixFileTypeMask;
            if (unixMode == UnixSymlinkMode)
            {
                state.HadUnknownLimitHit = true;
                failures.Add(new ComparisonFailure("Archive", entry.FullName, archivePath, "SymlinkBlocked",
                    $"Blocked symlink entry '{entry.FullName}' inside archive.", false));
                continue;
            }

            // 2. ZIP Slip / path traversal check
            if (!TrySanitizeRelativePath(entry.FullName, out var safeRelPath))
            {
                state.HadUnknownLimitHit = true;
                failures.Add(new ComparisonFailure("Archive", entry.FullName, archivePath, "ZipSlipBlocked",
                    $"Blocked unsafe path traversal entry '{entry.FullName}'.", false));
                continue;
            }

            var ext = Path.GetExtension(entry.Name);
            bool isAssembly = AssemblyExtensions.Contains(ext);
            bool isNestedArchive = NestedArchiveExtensions.Contains(ext);
            if (!isAssembly && !isNestedArchive) continue;

            if (isNestedArchive && depth >= opts.MaxNestingDepth)
            {
                state.HadUnknownLimitHit = true;
                failures.Add(new ComparisonFailure("Archive", CombineVirtual(virtualPrefix, safeRelPath), archivePath, "NestingDepthExceeded",
                    $"Nested archive depth exceeded limit ({opts.MaxNestingDepth}); skipped '{entry.FullName}'.", false));
                continue;
            }

            var destSubDir = depth == 0 ? rootFull : Path.Combine(rootFull, $"_nested_{depth}_{Guid.NewGuid():N}");
            var destPath = Path.GetFullPath(Path.Combine(destSubDir, safeRelPath.Replace('/', Path.DirectorySeparatorChar)));

            if (!destPath.StartsWith(rootFull, StringComparison.OrdinalIgnoreCase))
            {
                state.HadUnknownLimitHit = true;
                failures.Add(new ComparisonFailure("Archive", entry.FullName, archivePath, "ZipSlipBlocked",
                    $"Resolved destination path escaped workspace root for '{entry.FullName}'.", false));
                continue;
            }

            Directory.CreateDirectory(Path.GetDirectoryName(destPath)!);

            // 3. Stream copy with real uncompressed byte accounting & ZIP Bomb ratio guard
            var copyResult = CopyEntryBounded(entry, destPath, opts, state, ct);
            if (!copyResult.Ok)
            {
                TryDeleteFile(destPath);
                state.HadUnknownLimitHit = true;
                failures.Add(new ComparisonFailure("Archive", CombineVirtual(virtualPrefix, safeRelPath), archivePath,
                    copyResult.ErrorCode!, copyResult.Message!, false));
                if (copyResult.ErrorCode == "MaxTotalBytesExceeded") return;
                continue;
            }

            var virtualPath = CombineVirtual(virtualPrefix, safeRelPath);
            if (isAssembly)
            {
                extractedEntries.Add(new ExtractedEntryInfo(virtualPath, destPath, copyResult.BytesWritten, depth));
            }
            else if (isNestedArchive)
            {
                try
                {
                    ExtractArchiveRecursive(
                        destPath,
                        virtualPath + "!",
                        outputRoot,
                        depth + 1,
                        opts,
                        state,
                        extractedEntries,
                        failures,
                        ct);
                }
                catch (Exception ex)
                {
                    state.HadUnknownLimitHit = true;
                    failures.Add(new ComparisonFailure("Archive", virtualPath, archivePath, "NestedArchiveCorrupt",
                        $"Failed to read nested archive '{virtualPath}': {ex.Message}", false));
                }
                finally
                {
                    // Delete intermediate nested archive file immediately once extracted
                    TryDeleteFile(destPath);
                }
            }
        }
    }

    private static (bool Ok, long BytesWritten, string? ErrorCode, string? Message) CopyEntryBounded(
        ZipArchiveEntry entry,
        string destPath,
        ArchiveSecurityOptions opts,
        ExtractionState state,
        CancellationToken ct)
    {
        long compressedSize = Math.Max(entry.CompressedLength, 1);
        long written = 0;
        var buffer = new byte[StreamBufferSize];

        using var input = entry.Open();
        using var output = new FileStream(destPath, FileMode.Create, FileAccess.Write, FileShare.None, StreamBufferSize);

        int read;
        while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
        {
            ct.ThrowIfCancellationRequested();
            written += read;
            state.TotalExtractedBytes += read;

            if (written > opts.MaxSingleFileBytes)
                return (false, written, "MaxSingleFileExceeded",
                    $"Entry '{entry.FullName}' exceeded max single-file size of {opts.MaxSingleFileBytes / (1024 * 1024)} MB.");

            if (state.TotalExtractedBytes > opts.MaxTotalExtractedBytes)
                return (false, written, "MaxTotalBytesExceeded",
                    $"Archive total extracted bytes exceeded limit of {opts.MaxTotalExtractedBytes / (1024 * 1024)} MB.");

            if (written >= RatioCheckMinBytes && (double)written / compressedSize > opts.MaxCompressionRatio)
                return (false, written, "ZipBombRatioExceeded",
                    $"Entry '{entry.FullName}' compression ratio {(double)written / compressedSize:F1}x exceeded safety limit {opts.MaxCompressionRatio:F0}x.");

            output.Write(buffer, 0, read);
        }

        return (true, written, null, null);
    }

    internal static bool TrySanitizeRelativePath(string rawEntryName, out string normalized)
    {
        normalized = "";
        if (string.IsNullOrWhiteSpace(rawEntryName)) return false;

        var unified = rawEntryName.Replace('\\', '/');
        if (unified.StartsWith('/') || unified.Contains(':')) return false;

        var parts = unified.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (parts.Length == 0) return false;

        foreach (var part in parts)
        {
            if (part is "." or ".." || part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
                return false;
        }

        normalized = string.Join('/', parts);
        return true;
    }

    private static string CombineVirtual(string prefix, string rel)
        => string.IsNullOrEmpty(prefix) ? rel : $"{prefix}/{rel}";

    private static void TryDeleteFile(string path)
    {
        try { if (File.Exists(path)) File.Delete(path); } catch { }
    }

    private static void TryDeleteDir(string path)
    {
        try { if (Directory.Exists(path)) Directory.Delete(path, recursive: true); } catch { }
    }
}
