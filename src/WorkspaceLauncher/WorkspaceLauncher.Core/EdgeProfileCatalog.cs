using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace WorkspaceLauncher.Core
{
    /// <summary>Edge Profile 目录与显示名（来自 Local State 的 profile.info_cache）。</summary>
    public sealed class EdgeProfileInfo
    {
        public string DirectoryName { get; set; } = string.Empty;
        public string DisplayName { get; set; } = string.Empty;

        public string DisplayText => string.IsNullOrWhiteSpace(DisplayName) || string.Equals(DisplayName, DirectoryName, StringComparison.OrdinalIgnoreCase)
            ? DirectoryName
            : $"{DisplayName}（{DirectoryName}）";
    }

    /// <summary>
    /// 只读解析 Edge 的 Local State，枚举可用 Profile 候选目录名；不改动 Edge 配置。
    /// </summary>
    public static class EdgeProfileCatalog
    {
        public static string DefaultUserDataDir => Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Microsoft", "Edge", "User Data");

        public static IReadOnlyList<EdgeProfileInfo> ReadProfiles(out string warning)
            => ReadProfiles(null, out warning);

        public static IReadOnlyList<EdgeProfileInfo> ReadProfiles(string userDataDir, out string warning)
        {
            warning = string.Empty;
            string dir = string.IsNullOrWhiteSpace(userDataDir) ? DefaultUserDataDir : userDataDir;
            string localStatePath = Path.Combine(dir, "Local State");

            if (!File.Exists(localStatePath))
            {
                warning = $"未找到 Edge Local State 文件：{localStatePath}";
                return Array.Empty<EdgeProfileInfo>();
            }

            try
            {
                using (JsonDocument doc = JsonDocument.Parse(File.ReadAllText(localStatePath)))
                {
                    JsonElement root = doc.RootElement;
                    if (root.ValueKind != JsonValueKind.Object
                        || !TryGetPropertyIgnoreCase(root, "profile", out JsonElement profile)
                        || profile.ValueKind != JsonValueKind.Object
                        || !TryGetPropertyIgnoreCase(profile, "info_cache", out JsonElement infoCache)
                        || infoCache.ValueKind != JsonValueKind.Object)
                    {
                        warning = "Edge Local State 中没有 profile.info_cache 记录。";
                        return Array.Empty<EdgeProfileInfo>();
                    }

                    var result = new List<EdgeProfileInfo>();
                    foreach (JsonProperty prop in infoCache.EnumerateObject())
                    {
                        string directoryName = (prop.Name ?? string.Empty).Trim();
                        if (!ConfigValidator.IsSafeProfileDirectoryName(directoryName)) continue;

                        string displayName = string.Empty;
                        if (prop.Value.ValueKind == JsonValueKind.Object
                            && TryGetPropertyIgnoreCase(prop.Value, "name", out JsonElement nameEl)
                            && nameEl.ValueKind == JsonValueKind.String)
                        {
                            displayName = nameEl.GetString() ?? string.Empty;
                        }

                        result.Add(new EdgeProfileInfo
                        {
                            DirectoryName = directoryName,
                            DisplayName = string.IsNullOrWhiteSpace(displayName) ? directoryName : displayName
                        });
                    }

                    if (result.Count == 0)
                    {
                        warning = "Edge Local State 中没有可用的 Profile 记录。";
                        return Array.Empty<EdgeProfileInfo>();
                    }

                    return result
                        .OrderBy(p => p.DirectoryName, StringComparer.OrdinalIgnoreCase)
                        .ToList();
                }
            }
            catch (Exception ex)
            {
                warning = "解析 Edge Local State 失败：" + ex.Message;
                return Array.Empty<EdgeProfileInfo>();
            }
        }

        private static bool TryGetPropertyIgnoreCase(JsonElement obj, string name, out JsonElement value)
        {
            foreach (JsonProperty prop in obj.EnumerateObject())
            {
                if (string.Equals(prop.Name, name, StringComparison.OrdinalIgnoreCase))
                {
                    value = prop.Value;
                    return true;
                }
            }
            value = default;
            return false;
        }
    }
}
