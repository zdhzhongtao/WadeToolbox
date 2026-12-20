using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace MdViewer.Core
{
    /// <summary>
    /// 使用痕迹：最近打开、阅读位置、上次目录、会话标签。
    ///
    /// 从 settings.json 里拆出来单独存 <c>%APPDATA%\MdViewer\history.json</c>：
    /// 设置是"我想怎么显示"，历史是"我看过什么"，两者寿命和体量完全不同。
    /// 历史坏了大不了重来，不能连累主题/字体/关联这些配置；反过来清理历史也不该动配置。
    /// </summary>
    public sealed class HistoryData
    {
        public int Version { get; set; } = 1;

        public List<RecentEntry> RecentEntries { get; set; } = new List<RecentEntry>();

        /// <summary>旧版只有路径的列表，仅用于迁移；迁移后清空，不再写入。</summary>
        [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
        public List<string> RecentFiles { get; set; }

        /// <summary>每篇文档读到哪儿（0~1 的比例）。Windows 路径不区分大小写。</summary>
        public Dictionary<string, double> ScrollPositions { get; set; } = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);

        public string LastDir { get; set; } = string.Empty;

        public string LastDocument { get; set; } = string.Empty;

        /// <summary>上次打开着的标签（会话恢复用）。</summary>
        public List<string> OpenTabs { get; set; } = new List<string>();

        /// <summary>被固定的标签（会话恢复后仍保持固定；关闭其他标签时保留）。</summary>
        public List<string> PinnedTabs { get; set; } = new List<string>();
    }

    /// <summary>history.json 的读写与迁移。</summary>
    public static class HistoryStore
    {
        /// <summary>阅读位置最多留多少篇。</summary>
        public const int MaxScrollPositions = 20;

        public static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
        };

        private static readonly MdViewerJsonContext JsonCtx = new MdViewerJsonContext(new JsonSerializerOptions(JsonOptions));

        public static string PathIn(string dataDir)
        {
            return Path.Combine(dataDir, "history.json");
        }

        /// <summary>
        /// 读历史。没有 history.json 时从老的 settings.json 里把这几项搬过来
        /// （0.5.x 之前它们都混在设置里）。
        /// </summary>
        public static HistoryData Load(string dataDir)
        {
            HistoryData data = null;

            try
            {
                if (File.Exists(PathIn(dataDir)))
                    data = AtomicFile.ReadJsonTyped(PathIn(dataDir), JsonCtx.HistoryData);
            }
            catch (Exception)
            {
                data = null;
            }

            if (data == null) data = ReadLegacy(dataDir);

            Normalize(data);
            return data;
        }

        /// <summary>从旧 settings.json 读历史字段；读不到就给空历史。</summary>
        private static HistoryData ReadLegacy(string dataDir)
        {
            try
            {
                string settingsPath = SettingsStore.PathIn(dataDir);
                if (!File.Exists(settingsPath)) return new HistoryData();

                string json = File.ReadAllText(settingsPath);
                if (string.IsNullOrWhiteSpace(json)) return new HistoryData();

                // 旧字段名与 HistoryData 一致，多出来的配置字段会被忽略
                var legacy = JsonSerializer.Deserialize(json, JsonCtx.HistoryData);
                if (legacy == null) return new HistoryData();

                if ((legacy.RecentEntries == null || legacy.RecentEntries.Count == 0)
                    && legacy.RecentFiles != null && legacy.RecentFiles.Count > 0)
                {
                    legacy.RecentEntries = RecentFiles.FromLegacy(legacy.RecentFiles);
                }

                return legacy;
            }
            catch (Exception)
            {
                return new HistoryData();
            }
        }

        public static void Save(string dataDir, HistoryData data)
        {
            if (data == null) return;
            Normalize(data);
            Directory.CreateDirectory(dataDir);
            AtomicFile.WriteJsonTyped(PathIn(dataDir), data, JsonCtx.HistoryData);
        }

        /// <summary>清空历史（不删文件，写一份空历史，避免下次又把旧设置迁回来）。</summary>
        public static void Clear(string dataDir)
        {
            Save(dataDir, new HistoryData());
        }

        public static void Normalize(HistoryData data)
        {
            if (data == null) return;

            if (data.RecentEntries == null) data.RecentEntries = new List<RecentEntry>();
            data.RecentEntries = RecentFiles.Normalize(data.RecentEntries);
            data.RecentFiles = null;

            if (data.ScrollPositions == null)
            {
                data.ScrollPositions = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
            }
            else
            {
                var cleaned = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
                foreach (var pair in data.ScrollPositions)
                {
                    if (string.IsNullOrWhiteSpace(pair.Key)) continue;
                    if (double.IsNaN(pair.Value) || double.IsInfinity(pair.Value)
                        || pair.Value < 0 || pair.Value > 1)
                        continue;
                    cleaned[pair.Key] = pair.Value;
                }

                if (cleaned.Count > MaxScrollPositions)
                {
                    var keys = new List<string>(cleaned.Keys);
                    for (int i = 0; i < keys.Count - MaxScrollPositions; i++)
                        cleaned.Remove(keys[i]);
                }
                data.ScrollPositions = cleaned;
            }

            data.LastDir = (data.LastDir ?? string.Empty).Trim();
            data.LastDocument = (data.LastDocument ?? string.Empty).Trim();

            if (data.OpenTabs == null)
            {
                data.OpenTabs = new List<string>();
            }
            else
            {
                var kept = new List<string>();
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (string path in data.OpenTabs)
                {
                    if (string.IsNullOrWhiteSpace(path)) continue;
                    string full;
                    try { full = Path.GetFullPath(path.Trim()); }
                    catch (Exception) { full = path.Trim(); }
                    if (!seen.Add(full)) continue;
                    kept.Add(full);
                }
                if (kept.Count > 20) kept.RemoveRange(0, kept.Count - 20);
                data.OpenTabs = kept;
            }

            if (data.PinnedTabs == null)
            {
                data.PinnedTabs = new List<string>();
            }
            else
            {
                var open = new HashSet<string>(data.OpenTabs, StringComparer.OrdinalIgnoreCase);
                var kept = new List<string>();
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (string path in data.PinnedTabs)
                {
                    if (string.IsNullOrWhiteSpace(path)) continue;
                    string full;
                    try { full = Path.GetFullPath(path.Trim()); }
                    catch (Exception) { full = path.Trim(); }
                    if (!open.Contains(full)) continue;
                    if (!seen.Add(full)) continue;
                    kept.Add(full);
                }
                data.PinnedTabs = kept;
            }
        }
    }
}
