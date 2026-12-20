using System.Text.RegularExpressions;

namespace DocForge.Core.Scanning
{
    public enum ScanSeverity
    {
        Warning = 1,
        Block = 2
    }

    public enum ReplacementKind
    {
        None = 0,
        Secret = 1,
        ConnectionStringSecret = 2,
        Email = 3,
        Phone = 4,
        IdCard = 5,
        DynamicsDomain = 6,
        PrivateIp = 7,
        LocalUserPath = 8,
        Hostname = 9,
        OrderId = 10,
        ManualReview = 11
    }

    public sealed class SecretRule
    {
        public string Id { get; set; } = string.Empty;
        public string Group { get; set; } = string.Empty;
        public string Name { get; set; } = string.Empty;
        public string Description { get; set; } = string.Empty;
        public ScanSeverity Severity { get; set; } = ScanSeverity.Warning;
        public ReplacementKind Replacement { get; set; } = ReplacementKind.None;
        public Regex Pattern { get; set; }
        public int ValueGroupIndex { get; set; } = 1;
        public int Priority { get; set; } = 50;
        public string SuggestedAction { get; set; } = string.Empty;
    }
}
