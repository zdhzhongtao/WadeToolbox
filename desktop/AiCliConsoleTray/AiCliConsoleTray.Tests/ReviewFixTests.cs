using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using AiCliConsoleTray.Core;
using Xunit;

namespace AiCliConsoleTray.Tests
{
    public class ReviewFixTests
    {
        [Fact]
        public void ParseStatusesReadsGuardrailsAndNormalizesDashModel()
        {
            const string json = """
                [
                  {"tool":"claude","provider":"火山","primary_model":"glm-5.3","tier_info":"effort=high","secret_masked":"****1234","exists":true,"parseable":true,"guardrail_errors":["1M 护栏"]},
                  {"tool":"codex","provider":"-","primary_model":"-","exists":false,"parseable":true,"secret_masked":"未设置"}
                ]
                """;
            List<ToolStatusInfo> statuses = CliDataParser.ParseStatuses(json);
            Assert.Equal(2, statuses.Count);
            Assert.Single(statuses[0].GuardrailErrors);
            Assert.True(statuses[0].HasGuardrailWarning);
            Assert.Equal("glm-5.3", statuses[0].DisplayModel);
            Assert.Contains("提供方：火山", statuses[0].StatusHint);
            Assert.Equal("未配置", statuses[1].DisplayModel);
            Assert.Contains("配置文件不存在", statuses[1].StatusHint);
        }

        [Fact]
        public void ParseSwitchSuccessReadsErrorsArrayFallback()
        {
            bool ok = CliDataParser.ParseSwitchSuccess("{\"ok\":false,\"message\":\"\",\"errors\":[\"备份失败\"]}", out string message);
            Assert.False(ok);
            Assert.Equal("备份失败", message);
        }

        [Fact]
        public void TryExtractErrorMessageParsesStdoutJsonError()
        {
            Assert.Equal("配置文件解析失败", CliDataParser.TryExtractErrorMessage("{\"ok\":false,\"error\":\"配置文件解析失败\"}"));
            Assert.Equal("", CliDataParser.TryExtractErrorMessage("[{\"tool\":\"claude\"}]"));
            Assert.Equal("", CliDataParser.TryExtractErrorMessage("not json"));
        }

        [Fact]
        public void BuildCmdLineQuotesPathsAndArgsForCmd()
        {
            string line = ProcessCliRunner.BuildCmdLine(
                @"C:\Program Files\WadeToolbox\cli\tools\AiCliConsole\aicli.cmd",
                new[] { "creds-health", "list", "--window", "7", "--json" });
            Assert.Equal("\"C:\\Program Files\\WadeToolbox\\cli\\tools\\AiCliConsole\\aicli.cmd\" creds-health list --window 7 --json", line);
            Assert.Equal("\"a b\"", ProcessCliRunner.QuoteForCmd("a b"));
            Assert.Equal("plain", ProcessCliRunner.QuoteForCmd("plain"));
        }

        [Fact]
        public void ProcessCliRunnerReportsMissingCommandClearly()
        {
            var runner = new ProcessCliRunner("");
            // 把 PATH 清空并切到不存在仓库 CLI 的临时目录，验证不会尝试执行裸命令
            string oldPath = Environment.GetEnvironmentVariable("PATH");
            string oldCmd = Environment.GetEnvironmentVariable("AICLI_CMD");
            try
            {
                Environment.SetEnvironmentVariable("PATH", "");
                Environment.SetEnvironmentVariable("AICLI_CMD", "");
                string resolved = runner.ResolveCommand();
                // 若机器仓库结构存在则可能解析到真实 aicli.cmd（应存在文件）
                if (!string.IsNullOrEmpty(resolved))
                    Assert.True(File.Exists(resolved));
            }
            finally
            {
                Environment.SetEnvironmentVariable("PATH", oldPath);
                Environment.SetEnvironmentVariable("AICLI_CMD", oldCmd);
            }
        }

        [Fact]
        public void ProcessCliRunnerRunsRealFakeCmd()
        {
            string dir = Path.Combine(Path.GetTempPath(), "aicli-tray-fake-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            try
            {
                string cmd = Path.Combine(dir, "aicli.cmd");
                File.WriteAllText(cmd, "@echo off\r\necho {\"ok\":true,\"message\":\"fine\"}\r\nexit /b 0\r\n");
                var runner = new ProcessCliRunner(cmd);
                CliResult res = runner.Run(new[] { "use", "claude", "p1", "--yes", "--json" }, 10000);
                Assert.True(res.Ok, res.StandardError);
                Assert.Contains("\"ok\":true", res.StandardOutput);
            }
            finally
            {
                if (Directory.Exists(dir)) Directory.Delete(dir, true);
            }
        }

        [Fact]
        public void SettingsStoreRecoversFromBackupWhenCorrupted()
        {
            string dir = Path.Combine(Path.GetTempPath(), "aicli-tray-cfg-" + Guid.NewGuid().ToString("N"));
            try
            {
                var settings = new TraySettings { WarningDays = 14, DarkTheme = true, AicliCommandPath = @"C:\x\aicli.cmd" };
                SettingsStore.Save(settings, dir);
                File.WriteAllText(Path.Combine(dir, "settings.json"), "{broken");
                TraySettings loaded = SettingsStore.Load(dir);
                Assert.Equal(14, loaded.WarningDays);
                Assert.True(loaded.DarkTheme);
                Assert.True(File.Exists(Path.Combine(dir, "settings.json.bak")));
            }
            finally
            {
                if (Directory.Exists(dir)) Directory.Delete(dir, true);
            }
        }

        [Fact]
        public void BalloonTextRespectsLimitAndSurrogatePairs()
        {
            var alerts = new List<CredAlertInfo>
            {
                new CredAlertInfo { Label = new string('证', 120) + "😀", Message = "剩余 1 天" },
            };
            string text = TrayCommandPlanner.BuildBalloonText(alerts);
            Assert.True(text.Length <= 200, "length=" + text.Length);
            Assert.False(string.IsNullOrEmpty(text));
        }
    }
}
