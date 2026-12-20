namespace DocForge.Core.Config
{
    public sealed class TemplateManifest
    {
        public string Id { get; set; } = "default";
        public string Name { get; set; } = "通用简约技术报告";
        public string Description { get; set; } = string.Empty;
        public string DotxFile { get; set; } = "default.dotx";
        public string CustomerProfile { get; set; } = string.Empty;
        public string AccentHex { get; set; } = "1E3A5F";
        public string SecondaryHex { get; set; } = "2563EB";
        public string HeadingFont { get; set; } = "Microsoft YaHei";
        public string BodyFont { get; set; } = "Microsoft YaHei";
        public string CodeFont { get; set; } = "Consolas";
        public string HeaderText { get; set; } = "{{title}}";
        public string FooterText { get; set; } = "{{project}} · 技术交付文档";
        public string ConfidentialLabel { get; set; } = "交付评审稿";
        public string CoverEyebrow { get; set; } = "TECHNICAL DELIVERY DOCUMENT";
        public bool IncludeCover { get; set; } = true;
        public bool IncludeToc { get; set; } = true;
    }

    public sealed class TemplateEntry
    {
        public TemplateManifest Manifest { get; set; } = new TemplateManifest();
        public string DotxPath { get; set; } = string.Empty;
        public bool IsBuiltIn { get; set; }
        public byte[] BuiltInDotxBytes { get; set; }

        public string DisplayName => Manifest.IsValidName()
            ? (IsBuiltIn ? Manifest.Name + "（内置通用）" : Manifest.Name + "（本地模板）")
            : Manifest.Id;

        public override string ToString() => DisplayName;
    }

    internal static class TemplateManifestExtensions
    {
        public static bool IsValidName(this TemplateManifest manifest)
        {
            return manifest != null && !string.IsNullOrWhiteSpace(manifest.Name);
        }
    }
}
