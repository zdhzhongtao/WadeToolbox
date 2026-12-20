using System;
using System.Collections.Generic;
using System.Text.Json;

namespace AiCliConsoleTray.Core
{
    public sealed class CliDataException : Exception
    {
        public CliDataException(string message) : base(message) { }
    }

    /// <summary>Parses the CLI's JSON output. Response bodies of /models are never handled here.</summary>
    public static class CliDataParser
    {
        public static List<ToolStatusInfo> ParseStatuses(string json)
        {
            JsonElement root = ParseRoot(json, "status");
            var result = new List<ToolStatusInfo>();
            if (root.ValueKind != JsonValueKind.Array)
            {
                return result;
            }
            foreach (JsonElement item in root.EnumerateArray())
            {
                if (item.ValueKind != JsonValueKind.Object)
                {
                    continue;
                }
                var info = new ToolStatusInfo
                {
                    Tool = Str(item, "tool"),
                    Provider = Str(item, "provider"),
                    PrimaryModel = Str(item, "primary_model"),
                    SecondaryModel = Str(item, "secondary_model"),
                    TierInfo = Str(item, "tier_info"),
                    SecretMasked = Str(item, "secret_masked"),
                    Error = Str(item, "error"),
                    Parseable = Bool(item, "parseable", true),
                    Exists = Bool(item, "exists", false),
                };
                if (item.TryGetProperty("guardrail_errors", out JsonElement guardrails)
                    && guardrails.ValueKind == JsonValueKind.Array)
                {
                    foreach (JsonElement g in guardrails.EnumerateArray())
                    {
                        if (g.ValueKind == JsonValueKind.String)
                        {
                            string text = g.GetString();
                            if (!string.IsNullOrWhiteSpace(text)) info.GuardrailErrors.Add(text);
                        }
                    }
                }
                result.Add(info);
            }
            return result;
        }

        public static List<PresetInfo> ParsePresets(string json)
        {
            JsonElement root = ParseRoot(json, "providers");
            var result = new List<PresetInfo>();
            if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("presets", out JsonElement presets))
            {
                return result;
            }
            foreach (JsonProperty toolProp in presets.EnumerateObject())
            {
                if (toolProp.Value.ValueKind != JsonValueKind.Array)
                {
                    continue;
                }
                foreach (JsonElement item in toolProp.Value.EnumerateArray())
                {
                    if (item.ValueKind != JsonValueKind.Object)
                    {
                        continue;
                    }
                    string name = Str(item, "name");
                    if (string.IsNullOrEmpty(name))
                    {
                        continue;
                    }
                    result.Add(new PresetInfo
                    {
                        Tool = toolProp.Name,
                        Name = name,
                        Model = Str(item, "model"),
                        Description = Str(item, "description"),
                    });
                }
            }
            result.Sort((a, b) => string.CompareOrdinal(a.Name, b.Name));
            return result;
        }

        public static List<CredAlertInfo> ParseCredAlerts(string json)
        {
            JsonElement root = ParseRoot(json, "creds-health");
            var result = new List<CredAlertInfo>();
            if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("items", out JsonElement items)
                || items.ValueKind != JsonValueKind.Array)
            {
                return result;
            }
            foreach (JsonElement item in items.EnumerateArray())
            {
                if (item.ValueKind != JsonValueKind.Object)
                {
                    continue;
                }
                string status = Str(item, "status");
                if (status != "expired" && status != "expiring")
                {
                    continue;
                }
                result.Add(new CredAlertInfo
                {
                    Id = Str(item, "id"),
                    Label = Str(item, "label"),
                    KindLabel = Str(item, "kind_label"),
                    ExpiresOn = Str(item, "expires_on"),
                    Status = status,
                    Message = Str(item, "message"),
                    RenewHint = Str(item, "renew_hint"),
                    Command = Str(item, "command"),
                });
            }
            result.Sort((a, b) =>
            {
                int byStatus = string.CompareOrdinal(a.Status, b.Status); // "expired" < "expiring"
                return byStatus != 0 ? byStatus : string.CompareOrdinal(a.ExpiresOn, b.ExpiresOn);
            });
            return result;
        }

        public static bool ParseSwitchSuccess(string json, out string message)
        {
            JsonElement root = ParseRoot(json, "use");
            message = "";
            if (root.ValueKind != JsonValueKind.Object)
            {
                return false;
            }
            bool ok = root.TryGetProperty("ok", out JsonElement okEl) && okEl.ValueKind == JsonValueKind.True;
            message = Str(root, "message");
            if (string.IsNullOrEmpty(message))
                message = Str(root, "error");
            if (string.IsNullOrEmpty(message) && root.TryGetProperty("errors", out JsonElement errors)
                && errors.ValueKind == JsonValueKind.Array && errors.GetArrayLength() > 0
                && errors[0].ValueKind == JsonValueKind.String)
            {
                message = errors[0].GetString() ?? "";
            }
            return ok;
        }

        /// <summary>从 CLI 的 --json 错误输出中提取 error/message 字段（可能出现在 stdout）。</summary>
        public static string TryExtractErrorMessage(string json)
        {
            if (string.IsNullOrWhiteSpace(json)) return "";
            try
            {
                using JsonDocument doc = JsonDocument.Parse(json);
                JsonElement root = doc.RootElement;
                if (root.ValueKind == JsonValueKind.Object)
                {
                    string err = Str(root, "error");
                    if (!string.IsNullOrEmpty(err)) return err;
                    string msg = Str(root, "message");
                    if (!string.IsNullOrEmpty(msg)) return msg;
                }
                else if (root.ValueKind == JsonValueKind.Array)
                {
                    // 状态数组可能带 guardrail_errors；这里不把告警当命令错误
                    return "";
                }
            }
            catch (JsonException)
            {
                // not JSON
            }
            return "";
        }

        private static JsonElement ParseRoot(string json, string command)
        {
            if (string.IsNullOrWhiteSpace(json))
            {
                throw new CliDataException("aicli " + command + " 未返回任何输出。");
            }
            try
            {
                using JsonDocument doc = JsonDocument.Parse(json);
                return doc.RootElement.Clone();
            }
            catch (JsonException exc)
            {
                throw new CliDataException("aicli " + command + " 输出不是合法 JSON：" + exc.Message);
            }
        }

        private static string Str(JsonElement item, string name)
        {
            if (!item.TryGetProperty(name, out JsonElement value)) return "";
            if (value.ValueKind == JsonValueKind.String) return value.GetString() ?? "";
            if (value.ValueKind == JsonValueKind.Null || value.ValueKind == JsonValueKind.Undefined) return "";
            return "";
        }

        private static bool Bool(JsonElement item, string name, bool fallback)
        {
            if (!item.TryGetProperty(name, out JsonElement value))
            {
                return fallback;
            }
            if (value.ValueKind == JsonValueKind.True) return true;
            if (value.ValueKind == JsonValueKind.False) return false;
            return fallback;
        }
    }
}
