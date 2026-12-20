using System.Threading;
using System.Threading.Tasks;

namespace DocForge.Core.Markdown
{
    public sealed class MermaidRenderOptions
    {
        public int Scale { get; set; } = 2;
        public int MaxWidthPx { get; set; } = 1400;
        public int TimeoutSeconds { get; set; } = 20;
        public string BackgroundHex { get; set; } = "#FFFFFF";
    }

    public sealed class MermaidRenderResult
    {
        public bool Success { get; set; }
        public byte[] PngBytes { get; set; }
        public int WidthPx { get; set; }
        public int HeightPx { get; set; }
        public string ErrorMessage { get; set; } = string.Empty;

        public static MermaidRenderResult Ok(byte[] pngBytes, int widthPx, int heightPx)
        {
            return new MermaidRenderResult
            {
                Success = true,
                PngBytes = pngBytes,
                WidthPx = widthPx,
                HeightPx = heightPx
            };
        }

        public static MermaidRenderResult Fail(string reason)
        {
            return new MermaidRenderResult
            {
                Success = false,
                ErrorMessage = reason ?? "Mermaid 离线渲染失败。"
            };
        }
    }

    public interface IMermaidRenderer
    {
        Task<MermaidRenderResult> RenderAsync(string mermaidCode, MermaidRenderOptions options, CancellationToken ct);
    }

    public sealed class NullMermaidRenderer : IMermaidRenderer
    {
        private readonly string _reason;

        public NullMermaidRenderer(string reason = "未启用离线 WebView2 Mermaid 渲染器")
        {
            _reason = reason;
        }

        public Task<MermaidRenderResult> RenderAsync(string mermaidCode, MermaidRenderOptions options, CancellationToken ct)
        {
            return Task.FromResult(MermaidRenderResult.Fail(_reason));
        }
    }
}
