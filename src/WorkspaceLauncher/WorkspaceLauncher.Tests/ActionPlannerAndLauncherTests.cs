using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Tests
{
    public class ActionPlannerAndLauncherTests
    {
        private sealed class RecordingProcessRunner : IProcessRunner
        {
            public List<ProcessStartInfo> Started { get; } = new List<ProcessStartInfo>();
            public void Start(ProcessStartInfo startInfo) => Started.Add(startInfo);
        }

        private sealed class FakeEdgeLocator : IEdgeLocator
        {
            public string EdgePath { get; set; } = @"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe";
            public HashSet<string> Profiles { get; } = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            public string FindEdgeExecutable() => EdgePath;
            public bool ProfileDirectoryExists(string profileDirectory) => Profiles.Contains(profileDirectory);
        }

        [Fact]
        public void PlanWorkStart_ExcludesAllProdUrls_AndFollowsDefinedOrder()
        {
            var project = new ProjectConfig
            {
                Id = "ccp",
                Name = "CCP",
                Browser = new BrowserConfig { ProfileDirectory = "Profile 1" },
                TestUrls = new List<UrlEntry>
                {
                    new UrlEntry { Id = "t1", Label = "T1", Url = "https://t1.example.invalid/" },
                    new UrlEntry { Id = "t2", Label = "T2", Url = "https://t2.example.invalid/" }
                },
                ProdUrls = new List<UrlEntry>
                {
                    new UrlEntry { Id = "p1", Label = "PROD", Url = "https://p1.example.invalid/" }
                },
                Folders = new List<FolderEntry>
                {
                    new FolderEntry { Id = "f1", Label = "Code", Path = @"C:\Code" }
                },
                Note = new NoteConfig { Id = "n1", Label = "Note", Type = "obsidian", Vault = "工作库", Path = @"CCP\排查.md" },
                Tools = new List<ToolEntry>
                {
                    new ToolEntry { Id = "tool1", Label = "Tool", Exe = @"C:\Tools\App.exe", Args = new List<string> { "--a", "b c" } }
                }
            };

            IReadOnlyList<LauncherAction> plan = ActionPlanner.PlanWorkStart(project);

            Assert.Equal(5, plan.Count);
            Assert.DoesNotContain(plan, a => a.IsProduction || a.Type == ActionType.ProdUrl);
            Assert.Equal(new[]
            {
                ActionType.TestUrl,
                ActionType.TestUrl,
                ActionType.Folder,
                ActionType.ObsidianNote,
                ActionType.Tool
            }, plan.Select(a => a.Type).ToArray());

            Assert.StartsWith("obsidian://open?vault=", plan[3].Target, StringComparison.Ordinal);
            Assert.Contains("CCP%2F", plan[3].Target, StringComparison.Ordinal);
        }

        [Fact]
        public void ProcessLauncher_BlocksProdUrlWithoutConfirmation()
        {
            var runner = new RecordingProcessRunner();
            var edge = new FakeEdgeLocator();
            edge.Profiles.Add("Profile 1");
            var launcher = new ProcessLauncher(runner, new FakeFileSystemProbe(), edge);

            var action = new LauncherAction
            {
                Type = ActionType.ProdUrl,
                IsProduction = true,
                Label = "PROD",
                Target = "https://prod.example.invalid/main.aspx",
                ProfileDirectory = "Profile 1"
            };

            ActionExecutionResult res = launcher.Launch(action, prodConfirmed: false);

            Assert.False(res.Success);
            Assert.Empty(runner.Started);
        }

        [Fact]
        public void ProcessLauncher_LaunchesProdUrlWithEdgeProfileArgList_AfterConfirmation()
        {
            var runner = new RecordingProcessRunner();
            var edge = new FakeEdgeLocator();
            edge.Profiles.Add("Profile 2");
            var launcher = new ProcessLauncher(runner, new FakeFileSystemProbe(), edge);

            var action = new LauncherAction
            {
                Type = ActionType.ProdUrl,
                IsProduction = true,
                Label = "PROD",
                Target = "https://prod.example.invalid/main.aspx",
                ProfileDirectory = "Profile 2"
            };

            ActionExecutionResult res = launcher.Launch(action, prodConfirmed: true);

            Assert.True(res.Success);
            ProcessStartInfo psi = Assert.Single(runner.Started);
            Assert.False(psi.UseShellExecute);
            Assert.Equal(edge.EdgePath, psi.FileName);
            Assert.Equal(new[] { "--profile-directory=Profile 2", "https://prod.example.invalid/main.aspx" }, psi.ArgumentList.ToArray());
        }

        [Fact]
        public void ProcessLauncher_FailsExplicitlyWhenEdgeProfileMissing_WithoutDefaultBrowserFallback()
        {
            var runner = new RecordingProcessRunner();
            var edge = new FakeEdgeLocator(); // Profile 3 not added
            var launcher = new ProcessLauncher(runner, new FakeFileSystemProbe(), edge);

            var action = new LauncherAction
            {
                Type = ActionType.TestUrl,
                Target = "https://test.example.invalid/",
                ProfileDirectory = "Profile 3"
            };

            ActionExecutionResult res = launcher.Launch(action);

            Assert.False(res.Success);
            Assert.Contains("Profile 不存在", res.Message, StringComparison.Ordinal);
            Assert.Empty(runner.Started);
        }

        [Fact]
        public void ProcessLauncher_UsesDefaultBrowserWhenProfileEmpty()
        {
            var runner = new RecordingProcessRunner();
            var launcher = new ProcessLauncher(runner, new FakeFileSystemProbe(), new FakeEdgeLocator());

            var action = new LauncherAction
            {
                Type = ActionType.TestUrl,
                Target = "https://test.example.invalid/home",
                ProfileDirectory = ""
            };

            ActionExecutionResult res = launcher.Launch(action);

            Assert.True(res.Success);
            ProcessStartInfo psi = Assert.Single(runner.Started);
            Assert.True(psi.UseShellExecute);
            Assert.Equal("https://test.example.invalid/home", psi.FileName);
        }

        [Fact]
        public void ProcessLauncher_ToolAndFolder_UseArgListAndReportMissingPaths()
        {
            var runner = new RecordingProcessRunner();
            var fs = new FakeFileSystemProbe();
            fs.Directories.Add(@"C:\Real\Code");
            fs.Files.Add(@"C:\Real\Tool.exe");
            var launcher = new ProcessLauncher(runner, fs, new FakeEdgeLocator());

            var okFolder = launcher.Launch(new LauncherAction { Type = ActionType.Folder, Target = @"C:\Real\Code" });
            var badFolder = launcher.Launch(new LauncherAction { Type = ActionType.Folder, Target = @"C:\Missing\Code" });
            var okTool = launcher.Launch(new LauncherAction
            {
                Type = ActionType.Tool,
                Target = @"C:\Real\Tool.exe",
                Arguments = new[] { "--path", @"C:\Dir With Spaces" }
            });
            var badTool = launcher.Launch(new LauncherAction { Type = ActionType.Tool, Target = @"C:\Missing\Tool.exe" });

            Assert.True(okFolder.Success);
            Assert.False(badFolder.Success);
            Assert.True(okTool.Success);
            Assert.False(badTool.Success);

            Assert.Equal(2, runner.Started.Count);
            Assert.False(runner.Started[0].UseShellExecute);
            Assert.EndsWith("explorer.exe", runner.Started[0].FileName, StringComparison.OrdinalIgnoreCase);
            Assert.Equal(new[] { @"C:\Real\Code" }, runner.Started[0].ArgumentList.ToArray());

            Assert.False(runner.Started[1].UseShellExecute);
            Assert.Equal(@"C:\Real\Tool.exe", runner.Started[1].FileName);
            Assert.Equal(new[] { "--path", @"C:\Dir With Spaces" }, runner.Started[1].ArgumentList.ToArray());
        }

        [Fact]
        public void ProcessLauncher_MarkdownFileNote_UsesConfiguredMdViewer()
        {
            var runner = new RecordingProcessRunner();
            var fs = new FakeFileSystemProbe();
            fs.Files.Add(@"C:\Tools\MdViewer.exe");
            fs.Files.Add(@"C:\Notes\readme.md");
            var launcher = new ProcessLauncher(runner, fs, new FakeEdgeLocator(), mdViewerPath: @"C:\Tools\MdViewer.exe");

            ActionExecutionResult res = launcher.Launch(new LauncherAction
            {
                Type = ActionType.FileNote,
                Target = @"C:\Notes\readme.md"
            });

            Assert.True(res.Success);
            ProcessStartInfo psi = Assert.Single(runner.Started);
            Assert.False(psi.UseShellExecute);
            Assert.Equal(@"C:\Tools\MdViewer.exe", psi.FileName);
            Assert.Equal(new[] { @"C:\Notes\readme.md" }, psi.ArgumentList.ToArray());
        }
        [Fact]
        public void ProcessLauncher_RejectsBatchAndCmdTools()
        {
            var runner = new RecordingProcessRunner();
            var fs = new FakeFileSystemProbe();
            string cmd = @"C:\Tools\run.cmd";
            fs.Files.Add(cmd);
            var launcher = new ProcessLauncher(runner, fs, new FakeEdgeLocator());

            var action = new LauncherAction
            {
                Type = ActionType.Tool,
                Label = "危险脚本",
                Target = cmd,
                Arguments = new[] { "& calc" }
            };

            ActionExecutionResult res = launcher.Launch(action);
            Assert.False(res.Success);
            Assert.Empty(runner.Started);
            Assert.Contains(".bat / .cmd", res.Message);
        }

    }
}