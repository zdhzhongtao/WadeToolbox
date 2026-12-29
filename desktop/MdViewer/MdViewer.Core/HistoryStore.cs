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

        /// <summary>阅读位置最近访问顺序（越靠后越最近使用），用于 LRU 淘汰，不依赖 Dictionary 枚举顺序。</summary>
        public List<string> ScrollRecency { get; set; } = new List<string>();

        public string LastDir { get; set; } = string.Empty;

        public string LastDocument { get; set; } = string.Empty;

        /// <summary>上次打开着的标签（会话恢复用）。</summary>
        public List<string> OpenTabs { get; set; } = new List<string>();

        /// <summary>被固定的标签（会话恢复后仍保持固定；关闭其他标签时保留）。</summary>
        public List<string> PinnedTabs { get; set; } = new List<string>();

        /// <summary>每个标签的编辑/阅读模式（仅记录非默认 read 的值：split / ir）。</summary>
        public Dictionary<string, string> TabModes { get; set; } = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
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

        /// <summary>记录一篇文档的阅读位置，并把该文档移到 LRU 最近端。</summary>
        public static void RecordScroll(HistoryData data, string path, double ratio)
        {
            if (data == null || string.IsNullOrEmpty(path)) return;
            if (double.IsNaN(ratio) || double.IsInfinity(ratio)) ratio = 0;
            if (ratio < 0) ratio = 0;
            if (ratio > 1) ratio = 1;
            ratio = Math.Round(ratio, 4);

            if (data.ScrollPositions == null)
                data.ScrollPositions = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
            if (data.ScrollRecency == null) data.ScrollRecency = new List<string>();

            data.ScrollPositions[path] = ratio;
            TouchRecency(data, path);
            HistoryStoreTrimScroll(data);
        }

        /// <summary>读取（回忆）一篇文档的阅读位置时刷新其最近访问顺序。</summary>
        public static void TouchScroll(HistoryData data, string path)
        {
            if (data == null || string.IsNullOrEmpty(path) || data.ScrollPositions == null) return;
            if (!data.ScrollPositions.ContainsKey(path)) return;
            if (data.ScrollRecency == null) data.ScrollRecency = new List<string>();
            TouchRecency(data, path);
            HistoryStoreTrimScroll(data);
        }

        private static void TouchRecency(HistoryData data, string path)
        {
            string existing = null;
            for (int i = 0; i < data.ScrollRecency.Count; i++)
            {
                if (string.Equals(data.ScrollRecency[i], path, StringComparison.OrdinalIgnoreCase))
                {
                    existing = data.ScrollRecency[i];
                    data.ScrollRecency.RemoveAt(i);
                    break;
                }
            }
            data.ScrollRecency.Add(existing ?? path);
        }

        private static void HistoryStoreTrimScroll(HistoryData data)
        {
            if (data.ScrollRecency.Count <= MaxScrollPositions) return;
            // 清理不在字典里的脏键，再从最旧端淘汰直到数量达标
            for (int i = data.ScrollRecency.Count - 1; i >= 0; i--)
            {
                if (!data.ScrollPositions.ContainsKey(data.ScrollRecency[i]))
                    data.ScrollRecency.RemoveAt(i);
            }
            int excess = data.ScrollRecency.Count - MaxScrollPositions;
            for (int i = 0; i < excess; i++)
            {
                string oldest = data.ScrollRecency[0];
                data.ScrollRecency.RemoveAt(0);
                data.ScrollPositions.Remove(oldest);
            }
        }

        /// <summary>将任意标签模式字符串归一化为 read / split / ir。</summary>
        public static string NormalizeTabMode(string mode)
        {
            if (string.IsNullOrWhiteSpace(mode)) return "read";
            string m = mode.Trim().ToLowerInvariant();
            if (m == "split" || m == "ir") return m;
            return "read";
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

                // 维护最近使用顺序：已在 ScrollRecency 里的排前面（按原顺序），未记录的补在最末尾
                var order = new List<string>();
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                if (data.ScrollRecency != null)
                {
                    foreach (string key in data.ScrollRecency)
                    {
                        if (string.IsNullOrEmpty(key) || !cleaned.ContainsKey(key) || !seen.Add(key)) continue;
                        order.Add(key);
                    }
                }
                foreach (string key in cleaned.Keys)
                {
                    if (seen.Add(key)) order.Add(key);
                }

                // LRU 淘汰：从列表头（最久未访问）开始删，保留最近使用的 MaxScrollPositions 篇
                int excess = order.Count - MaxScrollPositions;
                for (int i = 0; i < excess; i++) cleaned.Remove(order[i]);

                data.ScrollPositions = cleaned;
                data.ScrollRecency = order.Count > MaxScrollPositions
                    ? order.GetRange(order.Count - MaxScrollPositions, MaxScrollPositions)
                    : order;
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

            if (data.TabModes == null)
            {
                data.TabModes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            }
            else
            {
                var open = new HashSet<string>(data.OpenTabs, StringComparer.OrdinalIgnoreCase);
                var cleanedModes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var pair in data.TabModes)
                {
                    if (string.IsNullOrWhiteSpace(pair.Key)) continue;
                    string mode = NormalizeTabMode(pair.Value);
                    if (mode == "read") continue;
                    string full;
                    try { full = Path.GetFullPath(pair.Key.Trim()); }
                    catch (Exception) { full = pair.Key.Trim(); }
                    if (!open.Contains(full)) continue;
                    cleanedModes[full] = mode;
                }
                data.TabModes = cleanedModes;
            }
        }
    }
}
