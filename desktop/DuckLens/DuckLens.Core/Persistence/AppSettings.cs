using System;
using System.IO;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace DuckLens.Core.Persistence
{
    /// <summary>%APPDATA%\WadeToolbox\DuckLens\settings.json 配置模型。</summary>
    public sealed class AppSettings
    {
        public int Version { get; set; } = 1;
        public string Theme { get; set; } = "light";
        public string DefaultEncoding { get; set; } = "auto";
        /// <summary>默认开启全文本读，防止长单号与前导零被推断丢精度。</summary>
        public bool DefaultAllText { get; set; } = true;
        public int DefaultPageSize { get; set; } = 2000;
        public string TableDiffPath { get; set; } = string.Empty;
        public string LastOpenDir { get; set; } = string.Empty;
        public string LastExportDir { get; set; } = string.Empty;
    }

    public static class SettingsStore
    {
        public static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            DefaultIgnoreCondition = JsonIgnoreCondition.Never
        };

        public static string PathIn(string dataDir) => Path.Combine(dataDir, "settings.json");

        public static AppSettings Load(string dataDir)
        {
            try
            {
                var loaded = AtomicFile.ReadJson<AppSettings>(PathIn(dataDir), JsonOptions);
                if (loaded == null) return new AppSettings();
                if (loaded.DefaultPageSize < 100 || loaded.DefaultPageSize > 50000)
                    loaded.DefaultPageSize = 2000;
                if (string.IsNullOrWhiteSpace(loaded.Theme))
                    loaded.Theme = "light";
                if (string.IsNullOrWhiteSpace(loaded.DefaultEncoding))
                    loaded.DefaultEncoding = "auto";
                return loaded;
            }
            catch
            {
                return new AppSettings();
            }
        }

        public static void Save(string dataDir, AppSettings settings)
        {
            if (settings == null) return;
            Directory.CreateDirectory(dataDir);
            AtomicFile.WriteJson(PathIn(dataDir), settings, JsonOptions);
        }
    }
}
