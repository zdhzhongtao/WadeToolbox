using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.Json.Serialization;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    /// <summary>%APPDATA%\WadeToolbox\WorkspaceLauncher\settings.json 的内容。</summary>
    public sealed class AppSettings
    {
        public int Version { get; set; } = 1;
        public string Theme { get; set; } = "light";
        public bool SortByRecent { get; set; } = true;
        public string LastSelectedProjectId { get; set; } = string.Empty;
        public string EdgeExecutablePath { get; set; } = string.Empty;
        public string MdViewerExecutablePath { get; set; } = string.Empty;
        /// <summary>生产主机名清单（host）：出现在清单中的主机禁止录入任意项目的 testUrls。</summary>
        public List<string> ProductionHosts { get; set; } = new List<string>();
        /// <summary>托盘常驻与全局热键（Alt+Space）呼出窗口；关闭后关闭主窗口即退出程序。</summary>
        public bool EnableTrayHotkey { get; set; } = true;
        /// <summary>WorkIndex 的 wi.cmd 路径（可选；留空则从 PATH 查找 wi.cmd）。</summary>
        public string WorkIndexCommandPath { get; set; } = string.Empty;
        /// <summary>EdgeIconFusion.exe 路径（可选；留空时自动在数据目录 / 桌面 / PATH 查找）。</summary>
        public string EdgeIconFusionPath { get; set; } = string.Empty;
        /// <summary>PersonalNote 库路径（CR 脚手架可选登记使用；留空默认 C:\1A.Work\Tools.Document\PersonalNote）。</summary>
        public string PersonalNoteVaultPath { get; set; } = string.Empty;
    }

    public static class SettingsStore
    {
        public static string PathIn(string dataDir) => Path.Combine(dataDir, "settings.json");

        public static AppSettings Load(string dataDir)
        {
            try
            {
                if (string.IsNullOrWhiteSpace(dataDir)) return new AppSettings();
                string path = PathIn(dataDir);
                return AtomicFile.ReadJson(path, LauncherJsonContext.Default.AppSettings) ?? new AppSettings();
            }
            catch
            {
                return new AppSettings();
            }
        }

        public static void Save(string dataDir, AppSettings settings)
        {
            if (settings == null || string.IsNullOrWhiteSpace(dataDir)) return;
            Directory.CreateDirectory(dataDir);
            string json = JsonSerializer.Serialize(settings, LauncherJsonContext.Default.AppSettings);
            AtomicFile.WriteAllText(PathIn(dataDir), json, writeBackup: true);
        }
    }
}
