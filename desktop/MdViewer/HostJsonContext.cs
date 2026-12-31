using System.Collections.Generic;
using System.Text.Json.Serialization;

namespace MdViewer
{
    /// <summary>
    /// 宿主 ↔ WebView2 页面通信的 System.Text.Json 源生成上下文：
    /// 消除冷启动首屏 PostToPage / SwapDoc / Theme / Restore / AnnotationsMoved 触发的反射序列化开销。
    /// </summary>
    [JsonSourceGenerationOptions(
        PropertyNameCaseInsensitive = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.Never)]
    [JsonSerializable(typeof(PageMessage))]
    [JsonSerializable(typeof(ThemeMessage))]
    [JsonSerializable(typeof(RestoreMessage))]
    [JsonSerializable(typeof(SwapDocMessage))]
    [JsonSerializable(typeof(List<MovedAnnotation>))]
    [JsonSerializable(typeof(string))]
    internal partial class HostJsonContext : JsonSerializerContext
    {
    }

    internal sealed class PageMessage
    {
        public string kind { get; set; }
        public string payload { get; set; }
    }

    internal sealed class ThemeMessage
    {
        public string kind { get; set; }
        public ThemePayload payload { get; set; }
    }

    internal sealed class ThemePayload
    {
        public string id { get; set; }
        public string mode { get; set; }
    }

    internal sealed class ScrollPayload
    {
        public int y { get; set; }
        public double ratio { get; set; }
        public int sourceLine { get; set; } = -1;
        public double sourceLineOffset { get; set; }
    }

    internal sealed class RestoreMessage
    {
        public string kind { get; set; }
        public ScrollPayload payload { get; set; }
    }

    internal sealed class SwapDocMessage
    {
        public string kind { get; set; }
        public SwapDocPayload payload { get; set; }
    }

    internal sealed class SwapDocPayload
    {
        public string docId { get; set; }
        public string title { get; set; }
        public string bodyHtml { get; set; }
        public bool wide { get; set; }
        public bool needMath { get; set; }
        public bool needMermaid { get; set; }
        public bool needHighlight { get; set; }
        public bool preserveScroll { get; set; }
        public int scrollY { get; set; }
        public double scrollRatio { get; set; }
        public int scrollSourceLine { get; set; } = -1;
        public double scrollSourceLineOffset { get; set; }
    }

    internal sealed class MovedAnnotation
    {
        public string id { get; set; }
        public int start { get; set; }
        public int end { get; set; }
        public string quote { get; set; }
    }
}
