using System;
using System.IO;
using System.Text;
using System.Text.Json;

namespace DocForge.Core.Config
{
    public static class ProfileStore
    {
        public static string PathIn(string dataDir) => Path.Combine(dataDir, "rules-custom.json");

        public static CustomRulesConfig Load(string dataDir)
        {
            string path = PathIn(dataDir);
            if (!File.Exists(path) && !File.Exists(path + ".bak"))
                return new CustomRulesConfig();

            var loaded = AtomicFile.ReadJson(path, DocForgeJsonContext.Default.CustomRulesConfig);
            return Normalize(loaded ?? new CustomRulesConfig());
        }

        public static CustomRulesConfig LoadFile(string filePath)
        {
            if (string.IsNullOrWhiteSpace(filePath) || !File.Exists(filePath))
                throw new FileNotFoundException("找不到自定义规则文件。", filePath);

            string json = File.ReadAllText(filePath, Encoding.UTF8);
            var loaded = JsonSerializer.Deserialize(json, DocForgeJsonContext.Default.CustomRulesConfig);
            return Normalize(loaded ?? new CustomRulesConfig());
        }

        public static void Save(string dataDir, CustomRulesConfig config)
        {
            if (config == null) throw new ArgumentNullException(nameof(config));
            Directory.CreateDirectory(dataDir);
            string json = JsonSerializer.Serialize(Normalize(config), DocForgeJsonContext.Default.CustomRulesConfig);
            AtomicFile.WriteAllText(PathIn(dataDir), json, writeBackup: true);
        }

        private static CustomRulesConfig Normalize(CustomRulesConfig config)
        {
            if (config.CustomerProfiles == null) config.CustomerProfiles = new System.Collections.Generic.List<CustomerProfile>();
            if (config.BlockedTerms == null) config.BlockedTerms = new System.Collections.Generic.List<string>();
            if (config.AllowlistValues == null) config.AllowlistValues = new System.Collections.Generic.List<string>();
            if (config.AllowlistPatterns == null) config.AllowlistPatterns = new System.Collections.Generic.List<string>();
            if (config.ExtraRegexRules == null) config.ExtraRegexRules = new System.Collections.Generic.List<CustomRegexRule>();

            foreach (var profile in config.CustomerProfiles)
            {
                if (profile.Aliases == null) profile.Aliases = new System.Collections.Generic.List<string>();
                if (profile.Domains == null) profile.Domains = new System.Collections.Generic.List<string>();
                if (profile.Keywords == null) profile.Keywords = new System.Collections.Generic.List<string>();
            }
            return config;
        }
    }
}
