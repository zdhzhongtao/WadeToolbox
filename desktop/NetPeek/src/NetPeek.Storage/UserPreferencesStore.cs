using System.Text.Json;
using NetPeek.Core.Models;

namespace NetPeek.Storage;

public sealed class UserPreferencesStore
{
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
            return JsonSerializer.Deserialize<UserPreferences>(json, JsonOpts) ?? new UserPreferences();
        }
        catch
        {
            return new UserPreferences();
        }
    }

    public void Save(UserPreferences preferences)
    {
        try
        {
            var dir = Path.GetDirectoryName(_settingsPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            var json = JsonSerializer.Serialize(preferences, JsonOpts);
            File.WriteAllText(_settingsPath, json);
        }
        catch
        {
            // Never crash UI on preference save errors
        }
    }
}
