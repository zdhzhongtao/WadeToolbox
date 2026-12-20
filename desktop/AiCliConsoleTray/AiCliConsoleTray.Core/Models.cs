using System;
using System.Collections.Generic;

namespace AiCliConsoleTray.Core
{
    /// <summary>One tool row from <c>aicli status --json</c>.</summary>
    public sealed class ToolStatusInfo
    {
        public string Tool { get; set; } = "";
        public string Provider { get; set; } = "";
        public string PrimaryModel { get; set; } = "";
        public string SecondaryModel { get; set; } = "";
        public string TierInfo { get; set; } = "";
        public string SecretMasked { get; set; } = "";
        public string Error { get; set; } = "";
        public List<string> GuardrailErrors { get; set; } = new List<string>();
        public bool Parseable { get; set; } = true;
        public bool Exists { get; set; }

        /// <summary>面板展示用模型名：未配置/解析失败时给出可读状态。</summary>
        public string DisplayModel
        {
            get
            {
                bool missing = string.IsNullOrWhiteSpace(PrimaryModel) || PrimaryModel.Trim() == "-";
                if (missing) return "未配置";
                return PrimaryModel;
            }
        }

        public string StatusHint
        {
            get
            {
                var parts = new List<string>();
                if (!Exists) parts.Add("配置文件不存在");
                else if (!Parseable) parts.Add("配置解析失败" + (string.IsNullOrWhiteSpace(Error) ? "" : "：" + Error));
                if (!string.IsNullOrWhiteSpace(Provider)) parts.Add("提供方：" + Provider);
                if (!string.IsNullOrWhiteSpace(SecretMasked)) parts.Add("密钥：" + SecretMasked);
                if (!string.IsNullOrWhiteSpace(TierInfo)) parts.Add("档位：" + TierInfo);
                if (GuardrailErrors != null && GuardrailErrors.Count > 0)
                    parts.Add("护栏告警：" + string.Join("；", GuardrailErrors));
                return string.Join(" ｜ ", parts);
            }
        }

        public bool HasGuardrailWarning => GuardrailErrors != null && GuardrailErrors.Count > 0;
    }

    /// <summary>One preset from the <c>aicli providers --json</c> catalog.</summary>
    public sealed class PresetInfo
    {
        public string Tool { get; set; } = "";
        public string Name { get; set; } = "";
        public string Model { get; set; } = "";
        public string Description { get; set; } = "";

        public string DisplayText => string.IsNullOrEmpty(Description)
            ? Name
            : Name + " — " + Description;
    }

    /// <summary>Expiring/expired credential entry from <c>aicli creds-health --json</c>.</summary>
    public sealed class CredAlertInfo
    {
        public string Id { get; set; } = "";
        public string Label { get; set; } = "";
        public string KindLabel { get; set; } = "";
        public string ExpiresOn { get; set; } = "";
        public string Status { get; set; } = "";
        public string Message { get; set; } = "";
        public string RenewHint { get; set; } = "";
        public string Command { get; set; } = "";

        public string DisplayText => Label + "（" + KindLabel + "，" + Message + "）";
    }

    /// <summary>Raw result of a CLI invocation (stdout/stderr may contain redacted text only).</summary>
    public sealed class CliResult
    {
        public int ExitCode { get; set; }
        public string StandardOutput { get; set; } = "";
        public string StandardError { get; set; } = "";
        public bool Ok => ExitCode == 0;
    }

    /// <summary>Persisted tray settings. Never stores credentials.</summary>
    public sealed class TraySettings
    {
        /// <summary>Explicit path to aicli.cmd; empty = auto-detect.</summary>
        public string AicliCommandPath { get; set; } = "";

        /// <summary>Credential warning window in days; matches the CLI default of 7.</summary>
        public int WarningDays { get; set; } = 7;

        public bool DarkTheme { get; set; }
    }
}
