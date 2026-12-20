using System;
using System.IO;
using System.Text;
using System.Text.Json;

namespace AiCliConsoleTray.Core
{
    /// <summary>JSON settings in %APPDATA%\WadeToolbox\AiCliConsoleTray\ (atomic .tmp → .bak, no secrets).</summary>
    public static class SettingsStore
    {
        public static string DataDir => Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            "WadeToolbox",
            "AiCliConsoleTray");

        public static string SettingsPath => Path.Combine(DataDir, "settings.json");

        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        };

        public static TraySettings Load(string dataDir = null)
        {
            string dir = string.IsNullOrEmpty(dataDir) ? DataDir : dataDir;
            string path = Path.Combine(dir, "settings.json");
            TraySettings settings = TryRead(path);
            if (settings == null)
            {
                settings = TryRead(path + ".bak");
                if (settings != null)
                {
                    TrayLog.Write("WARN", "settings.json 损坏，已从 .bak 恢复");
                }
                else
                {
                    if (File.Exists(path))
                    {
                        Quarantine(path);
                        TrayLog.Write("ERROR", "settings.json 损坏，已隔离并恢复默认设置");
                    }
                    settings = new TraySettings();
                }
            }
            if (settings.WarningDays <= 0 || settings.WarningDays > 365)
            {
                settings.WarningDays = 7;
            }
            settings.AicliCommandPath = (settings.AicliCommandPath ?? "").Trim().Trim('"');
            return settings;
        }

        private static TraySettings TryRead(string path)
        {
            try
            {
                if (!File.Exists(path)) return null;
                string json = File.ReadAllText(path, Encoding.UTF8);
                if (string.IsNullOrWhiteSpace(json)) return null;
                return JsonSerializer.Deserialize<TraySettings>(json, JsonOptions);
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static void Quarantine(string path)
        {
            try
            {
                string dir = Path.GetDirectoryName(path) ?? ".";
                string name = Path.GetFileName(path);
                string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss-fff");
                File.Move(path, Path.Combine(dir, name + ".corrupt-" + stamp), true);
                string[] olds = Directory.GetFiles(dir, name + ".corrupt-*");
                if (olds.Length > 5)
                {
                    Array.Sort(olds, StringComparer.Ordinal);
                    for (int i = 0; i < olds.Length - 5; i++)
                    {
                        try { File.Delete(olds[i]); } catch (Exception) { }
                    }
                }
            }
            catch (Exception)
            {
                // ignore quarantine failure
            }
        }

        public static void Save(TraySettings settings, string dataDir = null)
        {
            string dir = string.IsNullOrEmpty(dataDir) ? DataDir : dataDir;
            Directory.CreateDirectory(dir);
            string path = Path.Combine(dir, "settings.json");
            string tmp = path + "." + Environment.ProcessId + ".tmp";
            try
            {
                byte[] bytes = new UTF8Encoding(false).GetBytes(JsonSerializer.Serialize(settings, JsonOptions));
                using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    fs.Write(bytes, 0, bytes.Length);
                    fs.Flush(true);
                }
                File.Move(tmp, path, true);
                // 保留最近一份有效配置副本，settings.json 损坏时自动回退
                try { File.Copy(path, path + ".bak", true); } catch (Exception) { }
            }
            finally
            {
                try
                {
                    if (File.Exists(tmp))
                    {
                        File.Delete(tmp);
                    }
                }
                catch (Exception)
                {
                    // ignore cleanup failure
                }
            }
        }
    }

    /// <summary>Small rotating log for tray diagnostics; never logs credentials or prompts.</summary>
    public static class TrayLog
    {
        private const long MaxBytes = 256 * 1024;

        public static string LogPath => Path.Combine(SettingsStore.DataDir, "app.log");

        public static void Write(string level, string message)
        {
            try
            {
                Directory.CreateDirectory(SettingsStore.DataDir);
                var info = new FileInfo(LogPath);
                if (info.Exists && info.Length > MaxBytes)
                {
                    File.Copy(LogPath, LogPath + ".1", true);
                    File.WriteAllText(LogPath, "");
                }
                File.AppendAllText(LogPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " [" + level + "] " + message + Environment.NewLine);
            }
            catch (Exception)
            {
                // logging must never break the tray
            }
        }
    }
}
