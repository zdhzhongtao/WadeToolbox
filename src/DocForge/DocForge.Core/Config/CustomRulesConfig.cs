using System.Collections.Generic;

namespace DocForge.Core.Config
{
    /// <summary>
    /// %APPDATA%\WadeToolbox\DocForge\rules-custom.json 结构：
    /// 维护多客户防串名配置（S-05）、全局禁用词、自定义正则与白名单。仅本地维护，不入库。
    /// </summary>
    public sealed class CustomRulesConfig
    {
        public int SchemaVersion { get; set; } = 1;
        public List<CustomerProfile> CustomerProfiles { get; set; } = new List<CustomerProfile>();
        public List<string> BlockedTerms { get; set; } = new List<string>();
        public List<string> AllowlistValues { get; set; } = new List<string>();
        public List<string> AllowlistPatterns { get; set; } = new List<string>();
        public List<CustomRegexRule> ExtraRegexRules { get; set; } = new List<CustomRegexRule>();
    }

    public sealed class CustomerProfile
    {
        public string Id { get; set; } = string.Empty;
        public string Name { get; set; } = string.Empty;
        public List<string> Aliases { get; set; } = new List<string>();
        public List<string> Domains { get; set; } = new List<string>();
        public List<string> Keywords { get; set; } = new List<string>();

        public string DisplayName => string.IsNullOrWhiteSpace(Name) ? Id : Name;
    }

    public sealed class CustomRegexRule
    {
        public string Id { get; set; } = string.Empty;
        public string Name { get; set; } = string.Empty;
        public string Pattern { get; set; } = string.Empty;
        public string Severity { get; set; } = "Block";
        public string Description { get; set; } = string.Empty;
    }
}
