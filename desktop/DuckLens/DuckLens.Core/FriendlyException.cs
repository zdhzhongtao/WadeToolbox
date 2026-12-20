using System;

namespace DuckLens.Core
{
    /// <summary>可直接展示给用户的中文错误提示。</summary>
    public sealed class FriendlyException : Exception
    {
        public FriendlyException(string message) : base(message) { }
        public FriendlyException(string message, Exception innerException) : base(message, innerException) { }
    }
}
