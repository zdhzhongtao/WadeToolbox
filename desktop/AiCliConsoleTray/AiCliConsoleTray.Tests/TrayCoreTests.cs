using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using AiCliConsoleTray.Core;
using Xunit;

namespace AiCliConsoleTray.Tests
{
    public class TrayCoreTests
    {
        private const string StatusJson = """
            [
              {"tool":"claude","provider":"DeepSeek 原生","primary_model":"deepseek-v4-pro[1m]","secret_masked":"****1234","exists":true,"parseable":true},
              {"tool":"codex","provider":"火山","primary_model":"glm-5.3","exists":false,"parseable":true}
            ]
            """;

        private const string ProvidersJson = """
            {"providers":[],"presets":{
              "claude":[{"name":"ds-pro-1m","provider":"deepseek","model":"deepseek-v4-pro[1m]","description":"Pro(1M)"}],
              "codex":[{"name":"volc-glm-5.3","provider":"volc","model":"glm-5.3","description":"GLM"}]
            }}
            """;

        private const string CredsJson = """
            {"items":[
              {"id":"cert-ok","label":"正常证书","kind_label":".pfx 证书","status":"ok","expires_on":"2027-01-01","message":"剩余 300 天"},
              {"id":"pat-soon","label":"嘉士伯 PAT","kind_label":"ADO PAT","status":"expiring","expires_on":"2026-12-25","message":"剩余 5 天"},
              {"id":"cert-expired","label":"过期证书","kind_label":".pfx 证书","status":"expired","expires_on":"2026-12-18","message":"已过期 2 天"}
            ]}
            """;

        [Fact]
        public void ParseStatusesAndPresets()
        {
            List<ToolStatusInfo> statuses = CliDataParser.ParseStatuses(StatusJson);
            Assert.Equal(2, statuses.Count);
            Assert.Equal("deepseek-v4-pro[1m]", statuses[0].PrimaryModel);
            Assert.True(statuses[0].Exists);

            List<PresetInfo> presets = CliDataParser.ParsePresets(ProvidersJson);
            Assert.Equal(2, presets.Count);
            Assert.Equal("claude", presets[0].Tool);
            Assert.Equal("ds-pro-1m — Pro(1M)", presets[0].DisplayText);
        }

        [Fact]
        public void ParseCredsOnlyReturnsAlertsExpiredFirst()
        {
            List<CredAlertInfo> alerts = CliDataParser.ParseCredAlerts(CredsJson);
            Assert.Equal(2, alerts.Count);
            Assert.Equal("cert-expired", alerts[0].Id);
            Assert.Equal("pat-soon", alerts[1].Id);
            Assert.Contains("嘉士伯 PAT", alerts[1].DisplayText);
        }

        [Fact]
        public void MalformedJsonThrowsCliDataException()
        {
            Assert.Throws<CliDataException>(() => CliDataParser.ParseStatuses("not json"));
            Assert.Throws<CliDataException>(() => CliDataParser.ParsePresets(""));
        }

        [Fact]
        public void ParseSwitchSuccessReadsOkAndMessage()
        {
            Assert.True(CliDataParser.ParseSwitchSuccess("{\"ok\":true,\"message\":\"ok\"}", out string message));
            Assert.Equal("ok", message);
            Assert.False(CliDataParser.ParseSwitchSuccess("{\"ok\":false,\"error\":\"missing key\"}", out message));
            Assert.Equal("missing key", message);
        }

        [Fact]
        public void SwitchArgumentsAreAllowListed()
        {
            Assert.Equal(
                new[] { "use", "claude", "ds-pro-1m", "--yes", "--json" },
                TrayCommandPlanner.BuildSwitchArguments("claude", "ds-pro-1m"));
            Assert.Throws<ArgumentException>(() => TrayCommandPlanner.BuildSwitchArguments("claude", "x; calc.exe"));
            Assert.Throws<ArgumentException>(() => TrayCommandPlanner.BuildSwitchArguments("unknown", "preset"));
            Assert.Equal(
                new[] { "creds-health", "list", "--window", "7", "--json" },
                TrayCommandPlanner.CredentialsArguments(7));
            Assert.Equal(
                new[] { "creds-health", "list", "--window", "7", "--json" },
                TrayCommandPlanner.CredentialsArguments(0));
        }

        [Fact]
        public void BalloonTextTruncatesAndSummarizes()
        {
            var alerts = new List<CredAlertInfo>
            {
                new CredAlertInfo { Label = "A", Message = "已过期 2 天" },
                new CredAlertInfo { Label = "B", Message = "剩余 1 天" },
            };
            string text = TrayCommandPlanner.BuildBalloonText(alerts);
            Assert.Contains("2 项凭据到期提醒", text);
            Assert.Contains("A", text);
            Assert.Equal("", TrayCommandPlanner.BuildBalloonText(new List<CredAlertInfo>()));

            var many = Enumerable.Range(0, 50)
                .Select(i => new CredAlertInfo { Label = "cred-" + i, Message = "剩余 1 天" })
                .ToList();
            Assert.True(TrayCommandPlanner.BuildBalloonText(many).Length <= 200);
        }

        [Fact]
        public void SettingsStoreRoundTripAndDefaults()
        {
            string dir = Path.Combine(Path.GetTempPath(), "aicli-tray-test-" + Guid.NewGuid().ToString("N"));
            try
            {
                var settings = new TraySettings
                {
                    AicliCommandPath = Path.Combine(dir, "aicli.cmd"),
                    WarningDays = 14,
                    DarkTheme = true,
                };
                SettingsStore.Save(settings, dir);
                Assert.False(Directory.GetFiles(dir, "*.tmp").Any());
                TraySettings loaded = SettingsStore.Load(dir);
                Assert.Equal(settings.AicliCommandPath, loaded.AicliCommandPath);
                Assert.Equal(14, loaded.WarningDays);
                Assert.True(loaded.DarkTheme);

                File.Delete(Path.Combine(dir, "settings.json"));
                Assert.Equal(14, SettingsStore.Load(dir).WarningDays); // 从 .bak 恢复
                File.Delete(Path.Combine(dir, "settings.json.bak"));
                Assert.Equal(7, SettingsStore.Load(dir).WarningDays);
            }
            finally
            {
                try
                {
                    Directory.Delete(dir, true);
                }
                catch (Exception)
                {
                    // ignore
                }
            }
        }
    }
}
