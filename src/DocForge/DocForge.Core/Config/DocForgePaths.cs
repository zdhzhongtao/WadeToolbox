using System;
using System.IO;

namespace DocForge.Core.Config
{
    /// <summary>
    /// DocForge 运行时数据目录约定。所有配置、模板、审计日志落在 %APPDATA%\WadeToolbox\DocForge\，
    /// 脱敏映射表与离线渲染缓存落在 %LOCALAPPDATA%\WadeToolbox\DocForge\，绝不污染源目录或交付输出目录。
    /// </summary>
    public static class DocForgePaths
    {
        public static string AppDataDir => Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            "WadeToolbox",
            "DocForge");

        public static string LocalAppDataDir => Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "WadeToolbox",
            "DocForge");

        public static string SettingsFile => Path.Combine(AppDataDir, "settings.json");

        public static string CustomRulesFile => Path.Combine(AppDataDir, "rules-custom.json");

        public static string UserTemplatesDir => Path.Combine(AppDataDir, "templates");

        public static string AuditLogFile => Path.Combine(AppDataDir, "app.log");

        public static string MapsDir => Path.Combine(LocalAppDataDir, "maps");

        public static string CacheDir => Path.Combine(LocalAppDataDir, "cache");

        public static string WebView2UserDataDir => Path.Combine(CacheDir, "webview2");

        public static string DefaultOutputDir => Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments),
            "DocForge-Output");

        public static void EnsureRuntimeDirectories()
        {
            Directory.CreateDirectory(AppDataDir);
            Directory.CreateDirectory(UserTemplatesDir);
            Directory.CreateDirectory(MapsDir);
        }

        /// <summary>判断 childPath 是否位于 parentPath 内部（或与 parentPath 相同），用于只读与隔离校验。</summary>
        public static bool IsSameOrSubPath(string candidatePath, string baseDir)
        {
            if (string.IsNullOrWhiteSpace(candidatePath) || string.IsNullOrWhiteSpace(baseDir))
                return false;

            string fullCandidate = NormalizeDir(candidatePath);
            string fullBase = NormalizeDir(baseDir);

            if (string.Equals(fullCandidate, fullBase, StringComparison.OrdinalIgnoreCase))
                return true;

            string baseWithSep = fullBase.EndsWith(Path.DirectorySeparatorChar)
                ? fullBase
                : fullBase + Path.DirectorySeparatorChar;
            return fullCandidate.StartsWith(baseWithSep, StringComparison.OrdinalIgnoreCase);
        }

        private static string NormalizeDir(string path)
        {
            string full = Path.GetFullPath(path);
            string root = Path.GetPathRoot(full) ?? string.Empty;
            string trimmed = full.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            // 保留盘符根目录（如 C:\）的分隔符，避免 TrimEnd 后变成 "C:" 导致比较异常
            return string.IsNullOrEmpty(trimmed) || string.Equals(trimmed, root.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar), StringComparison.OrdinalIgnoreCase)
                ? full
                : trimmed;
        }
    }
}
