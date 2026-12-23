using System;

namespace EdgeIconFusion.Core
{
    /// <summary>面向用户的友好错误（加载/合成/写入失败时携带可直接展示的中文说明）。</summary>
    public sealed class IconFusionException : Exception
    {
        public IconFusionException(string message) : base(message) { }
        public IconFusionException(string message, Exception inner) : base(message, inner) { }
    }
}
