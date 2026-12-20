using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    /// <summary>
    /// 集中管理的 System.Text.Json 源生成上下文。
    /// 保证中文不转义为 \uXXXX、输出缩进可读、camelCase 字段名稳定。
    /// </summary>
    [JsonSourceGenerationOptions(
        WriteIndented = true,
        PropertyNamingPolicy = JsonKnownNamingPolicy.CamelCase,
        PropertyNameCaseInsensitive = true,
        AllowTrailingCommas = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull)]
    [JsonSerializable(typeof(WorkspaceConfig))]
    [JsonSerializable(typeof(ProjectConfig))]
    [JsonSerializable(typeof(AppSettings))]
    [JsonSerializable(typeof(UsageData))]
    public partial class LauncherJsonContext : JsonSerializerContext
    {
        public static readonly LauncherJsonContext Readable = new LauncherJsonContext(CreateReadableOptions());

        public static JsonSerializerOptions CreateReadableOptions()
        {
            return new JsonSerializerOptions
            {
                WriteIndented = true,
                PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
                PropertyNameCaseInsensitive = true,
                AllowTrailingCommas = true,
                DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
                Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping
            };
        }
    }
}
