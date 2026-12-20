using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Tests
{
    public class ReviewFixTests
    {
        private sealed class ReviewProcessRunner : IProcessRunner
        {
            public List<System.Diagnostics.ProcessStartInfo> Started { get; } = new List<System.Diagnostics.ProcessStartInfo>();
            public void Start(System.Diagnostics.ProcessStartInfo startInfo) => Started.Add(startInfo);
        }

        private sealed class ReviewEdgeLocator : IEdgeLocator
        {
            public string FindEdgeExecutable() => @"C:\Program Files\Microsoft\Edge\Application\msedge.exe";
            public bool ProfileDirectoryExists(string profileDirectory) => true;
        }

        private static string NewTempDir() =>
            Path.Combine(Path.GetTempPath(), "wl-review-" + Guid.NewGuid().ToString("N"));

        private static WorkspaceConfig MakeConfig(params ProjectConfig[] projects) => new WorkspaceConfig
        {
            SchemaVersion = 1,
            Projects = projects.ToList()
        };

        private static ProjectConfig MakeProject(string id, string name = null) => new ProjectConfig
        {
            Id = id,
            Name = name ?? id.ToUpperInvariant(),
            Browser = new BrowserConfig { ProfileDirectory = "Default" }
        };

        [Fact]
        public void ScopedSaveBlocksCrossProjectProdTestConflict()
        {
            string dir = NewTempDir();
            try
            {
                var store = new ConfigStore(dir);
                var fs = new FakeFileSystemProbe();
                var cfg = MakeConfig(
                    MakeProject("alpha"),
                    MakeProject("beta"));
                cfg.Projects[0].ProdUrls.Add(new UrlEntry
                {
                    Id = "p1",
                    Label = "生产",
                    Url = "https://org8.crm.dynamics.cn/main.aspx?appid=11111111-1111-1111-1111-111111111111"
                });
                store.Save(cfg, fs);

                // 给 beta 添加与 alpha 生产链接相同的测试链接；即使只按 beta 局部保存也必须拦截
                cfg.Projects[1].TestUrls.Add(new UrlEntry
                {
                    Id = "t1",
                    Label = "UAT",
                    Url = "https://org8.crm.dynamics.cn/main.aspx?appid=11111111-1111-1111-1111-111111111111"
                });
                var ex = Assert.Throws<ConfigValidationException>(() => store.Save(cfg, fs, new[] { "beta" }));
                Assert.Contains(ex.Validation.Errors, e => e.ProjectId == "beta" && e.Message.Contains("prodUrls") || e.ProjectId == "beta" && e.Message.Contains("testUrls"));
            }
            finally
            {
                if (Directory.Exists(dir)) Directory.Delete(dir, true);
            }
        }

        [Fact]
        public void ProductionHostListMatchesSubdomains()
        {
            var cfg = MakeConfig(MakeProject("alpha"));
            cfg.Projects[0].TestUrls.Add(new UrlEntry
            {
                Id = "t1",
                Label = "UAT",
                Url = "https://sub.crm.dynamics.cn/main.aspx"
            });
            var result = ConfigValidator.Validate(cfg, new FakeFileSystemProbe(), new[] { "crm.dynamics.cn" });
            Assert.Contains(result.Errors, e => e.Message.Contains("生产主机名清单"));
        }

        [Fact]
        public void LoadNormalizesNullProjectEntriesWithoutCrash()
        {
            string dir = NewTempDir();
            Directory.CreateDirectory(dir);
            try
            {
                string json = "{\"schemaVersion\":1,\"projects\":[null,{\"id\":\"alpha\",\"name\":\"Alpha\",\"testUrls\":[null],\"prodUrls\":null,\"folders\":null,\"tools\":null,\"scenes\":null,\"aliases\":null,\"browser\":null}]}";
                File.WriteAllText(Path.Combine(dir, "projects.json"), json);
                var store = new ConfigStore(dir);
                ConfigLoadResult loaded = store.Load();
                Assert.Equal(ConfigLoadStatus.Loaded, loaded.Status);
                Assert.Single(loaded.Config.Projects);
                Assert.NotNull(loaded.Config.Projects[0].TestUrls);
                Assert.Empty(loaded.Config.Projects[0].TestUrls);
                Assert.NotNull(loaded.Config.Projects[0].ProdUrls);
                Assert.NotNull(loaded.Config.Projects[0].Folders);
                Assert.NotNull(loaded.Config.Projects[0].Tools);
                Assert.NotNull(loaded.Config.Projects[0].Browser);
            }
            finally
            {
                if (Directory.Exists(dir)) Directory.Delete(dir, true);
            }
        }

        [Fact]
        public void ProcessLauncher_LaunchesLnkWithShellExecute()
        {
            var runner = new ReviewProcessRunner();
            var fs = new FakeFileSystemProbe();
            fs.Files.Add(@"C:\Tools\Shortcut.lnk");
            var launcher = new ProcessLauncher(runner, fs, new ReviewEdgeLocator());

            ActionExecutionResult res = launcher.Launch(new LauncherAction
            {
                Type = ActionType.Tool,
                Target = @"C:\Tools\Shortcut.lnk"
            });

            Assert.True(res.Success, res.Message);
            System.Diagnostics.ProcessStartInfo psi = Assert.Single(runner.Started);
            Assert.True(psi.UseShellExecute);
            Assert.Equal(@"C:\Tools\Shortcut.lnk", psi.FileName);
        }

        [Fact]
        public void ProcessLauncher_RejectsLnkWithArguments()
        {
            var runner = new ReviewProcessRunner();
            var fs = new FakeFileSystemProbe();
            fs.Files.Add(@"C:\Tools\Shortcut.lnk");
            var launcher = new ProcessLauncher(runner, fs, new ReviewEdgeLocator());

            ActionExecutionResult res = launcher.Launch(new LauncherAction
            {
                Type = ActionType.Tool,
                Target = @"C:\Tools\Shortcut.lnk",
                Arguments = new[] { "--flag" }
            });

            Assert.False(res.Success);
            Assert.Empty(runner.Started);
        }

        [Fact]
        public async Task ConnectivityProbe_DnsHangsTimeoutWithElapsed()
        {
            Func<string, CancellationToken, Task<IPAddress[]>> hangingResolver =
                (host, ct) => new TaskCompletionSource<IPAddress[]>().Task;

            ConnectivityResult result = await ConnectivityProbe.ProbeAsync(
                "example.invalid", 443, TimeSpan.FromMilliseconds(80), resolver: hangingResolver);

            Assert.False(result.DnsOk);
            Assert.Contains("超时", result.Error);
            Assert.True(result.ElapsedMs >= 0);
        }
    }
}
