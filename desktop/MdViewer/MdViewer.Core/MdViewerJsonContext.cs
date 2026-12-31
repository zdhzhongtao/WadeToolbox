using System.Collections.Generic;
using System.Text.Json.Serialization;

namespace MdViewer.Core
{
    /// <summary>
    /// 启动关键路径的 System.Text.Json 源生成上下文：
    /// 避免冷启动首次反序列化 settings.json / history.json / notes.json / themes.json 时触发反射元数据构图。
    /// </summary>
    [JsonSourceGenerationOptions(
        WriteIndented = true,
        PropertyNameCaseInsensitive = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.Never)]
    [JsonSerializable(typeof(AppSettings))]
    [JsonSerializable(typeof(HistoryData))]
    [JsonSerializable(typeof(NoteBook))]
    [JsonSerializable(typeof(List<PageAnnotationDto>))]
    [JsonSerializable(typeof(List<MarkdownThemeFile>))]
    [JsonSerializable(typeof(WorkspaceIndexSnapshot))]
    [JsonSerializable(typeof(WorkspaceSnapshotSession))]
    [JsonSerializable(typeof(SnapshotIndex))]
    [JsonSerializable(typeof(DraftRecoveryEntry))]
    internal partial class MdViewerJsonContext : JsonSerializerContext
    {
    }

    internal sealed class PageAnnotationDto
    {
        public string id { get; set; }
        public int start { get; set; }
        public int end { get; set; }
        public string quote { get; set; }
        public string kind { get; set; }
        public string note { get; set; }
        public string color { get; set; }
    }
}
