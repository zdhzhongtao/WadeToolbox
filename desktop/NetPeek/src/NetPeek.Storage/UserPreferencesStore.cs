using System.Text.Json;
using NetPeek.Core.Models;

namespace NetPeek.Storage;

public sealed class UserPreferencesStore
{
    public const int MaxRecentEntries = 15;
    public const int DefaultCacheMaxSizeMb = 512;
    public const int MinCacheMaxSizeMb = 64;
    public const int MaxCacheMaxSizeMb = 4096;

    private static readonly char[] InvalidPathChars = Path.GetInvalidPathChars();

    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase
    };

    private readonly string _settingsPath;

    public UserPreferencesStore(string? settingsPath = null)
    {
        _settingsPath = string.IsNullOrWhiteSpace(settingsPath)
            ? Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "NetPeek", "settings.json")
            : Path.GetFullPath(settingsPath);
    }

    public string SettingsPath => _settingsPath;

    public UserPreferences Load()
    {
        try
        {
            if (!File.Exists(_settingsPath))
                return new UserPreferences();
            var json = File.ReadAllText(_settingsPath);
            var prefs = JsonSerializer.Deserialize<UserPreferences>(json, JsonOpts) ?? new UserPreferences();
            Sanitize(prefs);
            return prefs;
        }
        catch
        {
            return new UserPreferences();
        }
    }

    public void Save(UserPreferences preferences)
    {
        string? tmpPath = null;
        try
        {
            Sanitize(preferences);
            var dir = Path.GetDirectoryName(_settingsPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            var json = JsonSerializer.Serialize(preferences, JsonOpts);
            tmpPath = $"{_settingsPath}.{Guid.NewGuid():N}.tmp";
            File.WriteAllText(tmpPath, json);
            File.Move(tmpPath, _settingsPath, overwrite: true);
            tmpPath = null;
        }
        catch
        {
            // Never crash UI on preference save errors
        }
        finally
        {
            if (tmpPath is not null)
            {
                try
                {
                    if (File.Exists(tmpPath))
                        File.Delete(tmpPath);
                }
                catch
                {
                    // Best-effort temp cleanup
                }
            }
        }
    }

    public static void Sanitize(UserPreferences preferences)
    {
        preferences.CacheMaxSizeMb = preferences.CacheMaxSizeMb <= 0
            ? DefaultCacheMaxSizeMb
            : Math.Clamp(preferences.CacheMaxSizeMb, MinCacheMaxSizeMb, MaxCacheMaxSizeMb);

        preferences.AdditionalSearchPaths ??= new List<string>();
        preferences.RecentFiles ??= new List<string>();
        preferences.RecentOpenEntries ??= new List<RecentOpenEntry>();
        preferences.RecentComparisons ??= new List<RecentComparisonEntry>();

        if (preferences.RecentOpenEntries.Count == 0 && preferences.RecentFiles.Count > 0)
        {
            var baseTime = DateTimeOffset.UtcNow;
            for (int i = 0; i < preferences.RecentFiles.Count; i++)
            {
                var normalized = TryNormalizePath(preferences.RecentFiles[i]);
                if (normalized is null || IsTemporaryWorkspacePath(normalized)) continue;
                var kind = InferKindFromPath(normalized);
                preferences.RecentOpenEntries.Add(new RecentOpenEntry(normalized, kind, baseTime.AddSeconds(-i)));
            }
        }

        var dedup = new Dictionary<string, RecentOpenEntry>(StringComparer.OrdinalIgnoreCase);
        foreach (var entry in preferences.RecentOpenEntries)
        {
            if (entry is null) continue;
            var normalized = TryNormalizePath(entry.Path);
            if (normalized is null || IsTemporaryWorkspacePath(normalized)) continue;
            var kind = Enum.IsDefined(entry.Kind) ? entry.Kind : InferKindFromPath(normalized);
            var clean = new RecentOpenEntry(normalized, kind, entry.LastOpenedUtc);
            if (!dedup.TryGetValue(normalized, out var existing) || clean.LastOpenedUtc > existing.LastOpenedUtc)
                dedup[normalized] = clean;
        }

        preferences.RecentOpenEntries = dedup.Values
            .OrderByDescending(e => e.LastOpenedUtc)
            .Take(MaxRecentEntries)
            .ToList();
    }

    public static string? TryNormalizePath(string? rawPath)
    {
        if (string.IsNullOrWhiteSpace(rawPath)) return null;
        var trimmed = rawPath.Trim();
        if (trimmed.IndexOfAny(InvalidPathChars) >= 0) return null;

        try
        {
            var full = Path.GetFullPath(trimmed);
            var root = Path.GetPathRoot(full);
            if (!string.IsNullOrEmpty(root) && full.Length > root.Length)
                full = full.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            return string.IsNullOrWhiteSpace(full) ? null : full;
        }
        catch
        {
            return null;
        }
    }

    public static bool RecordRecentOpen(
        UserPreferences preferences,
        string path,
        RecentOpenKind kind,
        DateTimeOffset? openedUtc = null)
    {
        var normalized = TryNormalizePath(path);
        if (normalized is null || IsTemporaryWorkspacePath(normalized))
            return false;

        preferences.RecentOpenEntries ??= new List<RecentOpenEntry>();
        var timestamp = openedUtc ?? DateTimeOffset.UtcNow;

        preferences.RecentOpenEntries.RemoveAll(e =>
            e is null ||
            string.Equals(TryNormalizePath(e.Path), normalized, StringComparison.OrdinalIgnoreCase));

        preferences.RecentOpenEntries.Insert(0, new RecentOpenEntry(normalized, kind, timestamp));
        if (preferences.RecentOpenEntries.Count > MaxRecentEntries)
            preferences.RecentOpenEntries.RemoveRange(MaxRecentEntries, preferences.RecentOpenEntries.Count - MaxRecentEntries);

        return true;
    }

    public static bool RemoveRecentOpen(UserPreferences preferences, string path)
    {
        var normalized = TryNormalizePath(path);
        if (normalized is null || preferences.RecentOpenEntries is null) return false;
        int removed = preferences.RecentOpenEntries.RemoveAll(e =>
            e is null ||
            string.Equals(TryNormalizePath(e.Path), normalized, StringComparison.OrdinalIgnoreCase));
        return removed > 0;
    }

    public static void ClearRecentOpen(UserPreferences preferences)
    {
        preferences.RecentOpenEntries?.Clear();
        preferences.RecentFiles?.Clear();
    }

    private static bool IsTemporaryWorkspacePath(string normalizedPath)
        => normalizedPath.Contains(Path.Combine("NetPeek", "Temp"), StringComparison.OrdinalIgnoreCase);

    private static RecentOpenKind InferKindFromPath(string normalizedPath)
    {
        if (normalizedPath.EndsWith(".zip", StringComparison.OrdinalIgnoreCase))
            return RecentOpenKind.SolutionZip;
        if (Directory.Exists(normalizedPath))
            return RecentOpenKind.Folder;
        return RecentOpenKind.File;
    }
}
