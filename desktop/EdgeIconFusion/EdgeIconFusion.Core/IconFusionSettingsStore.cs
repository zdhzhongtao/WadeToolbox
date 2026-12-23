using System;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace EdgeIconFusion.Core
{
    /// <summary>%APPDATA%\WadeToolbox\EdgeIconFusion\settings.json 内容。</summary>
    public sealed class IconFusionSettings
    {
        public int Version { get; set; } = 1;
        public string Theme { get; set; } = "light";
        public string LastSourcePath { get; set; } = string.Empty;
        public string LastProfileDirectory { get; set; } = string.Empty;
        public string LastExportDirectory { get; set; } = string.Empty;
        public bool UsePlate { get; set; } = true;
        public bool TrimTransparent { get; set; } = true;
        public double BadgeScale { get; set; } = 0.5;
        public bool OverwriteProfilePicturePng { get; set; }
        public string PreviewBackdrop { get; set; } = "checker";
    }

    [JsonSourceGenerationOptions(
        WriteIndented = true,
        PropertyNamingPolicy = JsonKnownNamingPolicy.CamelCase,
        PropertyNameCaseInsensitive = true,
        AllowTrailingCommas = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull)]
    [JsonSerializable(typeof(IconFusionSettings))]
    public partial class EdgeIconFusionJsonContext : JsonSerializerContext
    {
    }

    /// <summary>运行数据目录约定（可通过环境变量 EDGEICONFUSION_DATA_DIR 覆盖，便于隔离测试）。</summary>
    public static class IconFusionPaths
    {
        public static string DataDir => ResolveDataDir();

        public static string ResolveDataDir()
        {
            string env = Environment.GetEnvironmentVariable("EDGEICONFUSION_DATA_DIR");
            if (!string.IsNullOrWhiteSpace(env)) return Path.GetFullPath(env.Trim());
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                "WadeToolbox",
                "EdgeIconFusion");
        }

        public static string SettingsPath => Path.Combine(DataDir, "settings.json");
        public static string LogPath => Path.Combine(DataDir, "app.log");
        public static string BackupRoot => Path.Combine(DataDir, "backups");
        public static string CliResultPath => Path.Combine(DataDir, "cli-result.txt");
    }

    public static class IconFusionSettingsStore
    {
        public static string PathIn(string dataDir) => Path.Combine(dataDir, "settings.json");

        public static IconFusionSettings Load(string dataDir = null)
        {
            string dir = string.IsNullOrWhiteSpace(dataDir) ? IconFusionPaths.ResolveDataDir() : dataDir;
            string path = PathIn(dir);
            IconFusionSettings settings = TryRead(path);
            if (settings == null)
            {
                settings = TryRead(path + ".bak");
                if (settings == null) settings = new IconFusionSettings();
            }
            settings.BadgeScale = NormalizeScale(settings.BadgeScale);
            settings.Theme = string.Equals(settings.Theme, "dark", StringComparison.OrdinalIgnoreCase) ? "dark" : "light";
            settings.LastSourcePath = settings.LastSourcePath ?? string.Empty;
            settings.LastProfileDirectory = settings.LastProfileDirectory ?? string.Empty;
            settings.LastExportDirectory = settings.LastExportDirectory ?? string.Empty;
            settings.PreviewBackdrop = NormalizeBackdrop(settings.PreviewBackdrop);
            return settings;
        }

        public static string NormalizeBackdrop(string value)
        {
            if (string.Equals(value, "light", StringComparison.OrdinalIgnoreCase)) return "light";
            if (string.Equals(value, "dark", StringComparison.OrdinalIgnoreCase)) return "dark";
            return "checker";
        }

        public static void Save(IconFusionSettings settings, string dataDir = null)
        {
            if (settings == null) return;
            string dir = string.IsNullOrWhiteSpace(dataDir) ? IconFusionPaths.ResolveDataDir() : dataDir;
            Directory.CreateDirectory(dir);
            string path = PathIn(dir);
            string json = JsonSerializer.Serialize(settings, EdgeIconFusionJsonContext.Default.IconFusionSettings);
            string tmp = path + ".tmp";
            File.WriteAllText(tmp, json, new UTF8Encoding(false));
            if (File.Exists(path))
            {
                try { File.Copy(path, path + ".bak", true); } catch { }
            }
            File.Move(tmp, path, true);
        }

        public static double NormalizeScale(double value)
        {
            if (double.IsNaN(value) || double.IsInfinity(value)) return 0.5;
            return Math.Max(0.25, Math.Min(0.75, value));
        }

        private static IconFusionSettings TryRead(string path)
        {
            try
            {
                if (!File.Exists(path)) return null;
                string text = File.ReadAllText(path, Encoding.UTF8);
                if (string.IsNullOrWhiteSpace(text)) return null;
                return JsonSerializer.Deserialize(text, EdgeIconFusionJsonContext.Default.IconFusionSettings);
            }
            catch
            {
                return null;
            }
        }
    }
}
