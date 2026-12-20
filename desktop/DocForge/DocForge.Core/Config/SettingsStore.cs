using System;
using System.IO;
using System.Text.Json;

namespace DocForge.Core.Config
{
    public static class SettingsStore
    {
        public static string PathIn(string dataDir) => Path.Combine(dataDir, "settings.json");

        public static AppSettings Load(string dataDir)
        {
            string path = PathIn(dataDir);
            if (!File.Exists(path) && !File.Exists(path + ".bak"))
                return new AppSettings();

            var loaded = AtomicFile.ReadJson(path, DocForgeJsonContext.Default.AppSettings);
            if (loaded == null) return new AppSettings();
            if (loaded.MapRetentionDays <= 0) loaded.MapRetentionDays = 7;
            if (string.IsNullOrWhiteSpace(loaded.DefaultTemplateId)) loaded.DefaultTemplateId = "default";
            if (string.IsNullOrWhiteSpace(loaded.Theme)) loaded.Theme = "light";
            return loaded;
        }

        public static void Save(string dataDir, AppSettings settings)
        {
            if (settings == null) throw new ArgumentNullException(nameof(settings));
            Directory.CreateDirectory(dataDir);
            string json = JsonSerializer.Serialize(settings, DocForgeJsonContext.Default.AppSettings);
            AtomicFile.WriteAllText(PathIn(dataDir), json, writeBackup: true);
        }
    }
}
