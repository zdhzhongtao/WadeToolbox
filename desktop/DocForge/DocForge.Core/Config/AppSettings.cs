namespace DocForge.Core.Config
{
    public sealed class AppSettings
    {
        public int SchemaVersion { get; set; } = 1;
        public string Theme { get; set; } = "light";
        public string DefaultOutputDir { get; set; } = string.Empty;
        public string DefaultTemplateId { get; set; } = "default";
        public string DefaultCustomerProfileId { get; set; } = string.Empty;
        public bool EscalatePiiToBlock { get; set; }
        public bool EncryptMapsWithDpapi { get; set; } = true;
        public int MapRetentionDays { get; set; } = 7;
        public bool RenderMermaid { get; set; } = true;
        public bool ExportHtmlWithDocx { get; set; } = true;
        public bool IncludeCover { get; set; } = true;
        public bool IncludeToc { get; set; } = true;
        public bool ExportPdfWithDocx { get; set; }
        public string LastSourcePath { get; set; } = string.Empty;
    }
}
