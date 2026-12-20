using System.Collections.Generic;
using System.IO;

namespace DocForge.Core.Packager
{
    /// <summary>
    /// P1（M4）发布包基线对比、SHA-256 清单、交付 zip 打包与 OOXML 反向扫敏契约预留。
    /// </summary>
    public sealed class BaselineDiffItem
    {
        public string RelativePath { get; set; } = string.Empty;
        public string ChangeKind { get; set; } = string.Empty;
        public string OldSha256 { get; set; } = string.Empty;
        public string NewSha256 { get; set; } = string.Empty;
        public long SizeBytes { get; set; }
    }

    public sealed class ReleaseManifest
    {
        public string ReleaseName { get; set; } = string.Empty;
        public string GeneratedAtUtc { get; set; } = string.Empty;
        public List<BaselineDiffItem> Items { get; set; } = new List<BaselineDiffItem>();
    }

    public interface IBaselineDiffer
    {
        IReadOnlyList<BaselineDiffItem> Compare(string baselineDir, string currentDir);
    }

    public interface IReleaseZipper
    {
        string Pack(string currentDir, string outputZipPath, ReleaseManifest manifest);
    }

    public interface IOoxmlReverseScanner
    {
        IReadOnlyList<string> ExtractTextParts(Stream ooxmlStream);
    }
}
