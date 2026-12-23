using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Threading;
using System.Threading.Tasks;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Tests
{
    public class FeatureExtensionsTests
    {
        private static string NewTempDir()
        {
            string dir = Path.Combine(Path.GetTempPath(), "wl-tests-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            return dir;
        }

        private static void SafeDelete(string dir)
        {
            try { if (Directory.Exists(dir)) Directory.Delete(dir, recursive: true); } catch { }
        }

        private static ProjectConfig NewProjectWithChildren()
        {
            return new ProjectConfig
            {
                Id = "ccp",
                Name = "CCP",
                Browser = new BrowserConfig { ProfileDirectory = "Default" },
                TestUrls = new List<UrlEntry>
                {
                    new UrlEntry { Id = "t1", Label = "测试1", Url = "https://a.example.invalid/main" },
                    new UrlEntry { Id = "t2", Label = "测试2", Url = "https://b.example.invalid/main" }
                },
                ProdUrls = new List<UrlEntry>
                {
                    new UrlEntry { Id = "p1", Label = "生产", Url = "https://prod.example.invalid/main" }
                },
                Folders = new List<FolderEntry>
                {
                    new FolderEntry { Id = "f1", Label = "代码", Path = @"C:\Code" }
                },
                Tools = new List<ToolEntry>
                {
                    new ToolEntry { Id = "tool1", Label = "工具", Exe = @"C:\Tools\App.exe" }
                },
                Note = new NoteConfig { Id = "n1", Label = "笔记", Type = "obsidian", Vault = "VaultA", Path = "CCP/Note.md" }
            };
        }

        [Fact]
        public void PlanScene_FollowsActionIdsOrder_AndSkipsProdDuplicatesAndUnknown()
        {
            ProjectConfig project = NewProjectWithChildren();
            var scene = new SceneConfig
            {
                Id = "trouble",
                Name = "排障",
                ActionIds = new List<string> { "f1", "p1", "t1", "missing", "t1", "n1", "tool1" }
            };

            IReadOnlyList<LauncherAction> actions = ActionPlanner.PlanScene(project, scene);

            Assert.Equal(4, actions.Count);
            Assert.DoesNotContain(actions, a => a.IsProduction || a.Type == ActionType.ProdUrl || a.EntryId == "p1");
            Assert.Equal(new[] { "f1", "t1", "n1", "tool1" }, actions.Select(a => a.EntryId).ToArray());
            Assert.Equal(new[]
            {
                ActionType.Folder, ActionType.TestUrl, ActionType.ObsidianNote, ActionType.Tool
            }, actions.Select(a => a.Type).ToArray());
            Assert.Empty(ActionPlanner.PlanScene(project, null));
            Assert.Empty(ActionPlanner.PlanScene(project, new SceneConfig { Name = "空" }));
        }

        [Fact]
        public void ConfigValidator_ValidatesCrScaffoldWorkIndexAndScenes()
        {
            ProjectConfig project = NewProjectWithChildren();
            project.CrScaffold = new CrScaffoldConfig
            {
                WorkRoot = @"relative\CR",
                Prefix = "CR/1",
                SubDirs = new List<string> { "Code", "..\\evil" }
            };
            project.WorkIndexProject = "bad&name";
            project.Scenes = new List<SceneConfig>
            {
                new SceneConfig { Id = "s1", Name = "", ActionIds = new List<string> { "t1", "p1", "ghost", "t1" } },
                new SceneConfig { Id = "s1", Name = "重复 id", ActionIds = new List<string> { "f1" } }
            };

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.True(result.HasErrors);
            Assert.Contains(result.Errors, e => e.Field == "crScaffold.workRoot");
            Assert.Contains(result.Errors, e => e.Field == "crScaffold.prefix");
            Assert.Contains(result.Errors, e => e.Field == "crScaffold.subDirs[1]");
            Assert.Contains(result.Errors, e => e.Field == "workIndexProject");
            Assert.Contains(result.Errors, e => e.Field.StartsWith("scenes[0].name", StringComparison.Ordinal));
            Assert.Contains(result.Errors, e => e.Field == "scenes[1].id");
            Assert.Contains(result.Warnings, w => w.Field == "scenes[0].actionIds[1]" && w.Message.Contains("生产入口"));
        }

        [Fact]
        public void ConfigValidator_AcceptsValidSceneAndCrScaffold()
        {
            ProjectConfig project = NewProjectWithChildren();
            project.CrScaffold = new CrScaffoldConfig
            {
                WorkRoot = @"C:\Work\CR",
                Prefix = "CR",
                SubDirs = new List<string> { "Code", "Document", "Evidence" }
            };
            project.WorkIndexProject = "ccp";
            project.Scenes = new List<SceneConfig>
            {
                new SceneConfig { Id = "daily", Name = "日常开发", ActionIds = new List<string> { "t1", "f1", "n1" } }
            };

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.False(result.HasErrors, string.Join("; ", result.Errors.Select(e => e.ToString())));
        }

        [Fact]
        public void CrScaffoldService_CreatesDirsAndTemplate_WithProjectAndSourceFrontmatter()
        {
            string tempRoot = NewTempDir();
            try
            {
                string workRoot = Path.Combine(tempRoot, "CRRoot");
                ProjectConfig project = NewProjectWithChildren();
                project.CrScaffold = new CrScaffoldConfig
                {
                    WorkRoot = workRoot,
                    Prefix = "CR",
                    SubDirs = new List<string> { "Code", "Document", "Evidence" }
                };

                CrScaffoldResult result = CrScaffoldService.Create(project, new CrScaffoldRequest
                {
                    Kind = CrScaffoldKind.CR,
                    Number = "85412",
                    Date = new DateTime(2026, 12, 20)
                });

                Assert.True(result.Success, result.Message);
                Assert.Equal("CR85412.20261220", result.DirectoryName);
                string dir = Path.Combine(workRoot, "CR85412.20261220");
                Assert.Equal(dir, result.CreatedDirectory);
                Assert.True(Directory.Exists(dir));
                Assert.True(Directory.Exists(Path.Combine(dir, "Code")));
                Assert.True(Directory.Exists(Path.Combine(dir, "Document")));
                Assert.True(Directory.Exists(Path.Combine(dir, "Evidence")));
                Assert.Equal(Path.Combine(dir, "排查记录.md"), result.NotePath);
                string note = File.ReadAllText(result.NotePath);
                Assert.Contains("project: \"ccp\"", note);
                Assert.Contains("source: \"workspacelauncher\"", note);
                Assert.Contains("date: 2026-12-20", note);
                Assert.Contains("CR85412.20261220 排查记录", note);
                Assert.Contains("CR85412（CR）", note);
                Assert.Contains("CCP（ccp）", note);
            }
            finally
            {
                SafeDelete(tempRoot);
            }
        }

        [Fact]
        public void CrScaffoldService_RejectsExistingTargetBadNumberAndRelativeRoot()
        {
            string tempRoot = NewTempDir();
            try
            {
                string workRoot = Path.Combine(tempRoot, "CRRoot");
                ProjectConfig project = NewProjectWithChildren();
                project.CrScaffold = new CrScaffoldConfig { WorkRoot = workRoot, Prefix = "CR", SubDirs = new List<string> { "Code" } };

                Directory.CreateDirectory(Path.Combine(workRoot, "CR1.20261220"));
                CrScaffoldResult existing = CrScaffoldService.Create(project, new CrScaffoldRequest
                {
                    Number = "1",
                    Date = new DateTime(2026, 12, 20)
                });
                Assert.False(existing.Success);
                Assert.Contains("已存在", existing.Message);

                CrScaffoldResult traversal = CrScaffoldService.Create(project, new CrScaffoldRequest { Number = "..\\..\\evil" });
                Assert.False(traversal.Success);
                Assert.Contains("编号", traversal.Message);

                ProjectConfig relative = NewProjectWithChildren();
                relative.CrScaffold = new CrScaffoldConfig { WorkRoot = @"relative\CR" };
                CrScaffoldResult badRoot = CrScaffoldService.Create(relative, new CrScaffoldRequest { Number = "9" });
                Assert.False(badRoot.Success);
                Assert.Contains("绝对路径", badRoot.Message);

                ProjectConfig badSub = NewProjectWithChildren();
                badSub.CrScaffold = new CrScaffoldConfig { WorkRoot = workRoot, SubDirs = new List<string> { "..\\outside" } };
                CrScaffoldResult badSubResult = CrScaffoldService.Create(badSub, new CrScaffoldRequest { Number = "10" });
                Assert.False(badSubResult.Success);
                Assert.Contains("子目录", badSubResult.Message);
                Assert.False(Directory.Exists(Path.Combine(tempRoot, "outside")));
            }
            finally
            {
                SafeDelete(tempRoot);
            }
        }

        [Fact]
        public void CrScaffoldService_IssueAndProdCheckUseTheirOwnPrefix_AndRegisterToPersonalNote()
        {
            string tempRoot = NewTempDir();
            try
            {
                string workRoot = Path.Combine(tempRoot, "CRRoot");
                string vault = Path.Combine(tempRoot, "PersonalNote");
                Directory.CreateDirectory(vault);

                ProjectConfig project = NewProjectWithChildren();
                project.CrScaffold = new CrScaffoldConfig { WorkRoot = workRoot, Prefix = "CR" };

                CrScaffoldResult issue = CrScaffoldService.Create(project, new CrScaffoldRequest
                {
                    Kind = CrScaffoldKind.Issue,
                    Number = "A12",
                    Date = new DateTime(2026, 12, 20),
                    RegisterToPersonalNote = true,
                    PersonalNoteVaultPath = vault
                });

                Assert.True(issue.Success, issue.Message);
                Assert.Equal("IssueA12.20261220", issue.DirectoryName);
                Assert.True(Directory.Exists(Path.Combine(issue.CreatedDirectory, "Code")));
                Assert.False(string.IsNullOrWhiteSpace(issue.RegisteredNotePath));
                string reg = issue.RegisteredNotePath;
                Assert.True(File.Exists(reg));
                Assert.Equal(Path.Combine(vault, "_work", "WorkspaceLauncher", "IssueA12.20261220.md"), reg);
                string content = File.ReadAllText(reg);
                Assert.Contains("source: \"workspacelauncher\"", content);
                Assert.Contains("project: \"ccp\"", content);
                Assert.Contains("archived: 2026-12-20", content);
                Assert.Contains("IssueA12.20261220", content);

                CrScaffoldResult prodCheck = CrScaffoldService.Create(project, new CrScaffoldRequest
                {
                    Kind = CrScaffoldKind.ProdCheck,
                    Number = "P7",
                    Date = new DateTime(2026, 12, 20)
                });
                Assert.True(prodCheck.Success, prodCheck.Message);
                Assert.Equal("ProdCheckP7.20261220", prodCheck.DirectoryName);

                // 登记目标已存在时不覆盖（脚手架也需重新创建到新编号场景外）：
                string second = Path.Combine(tempRoot, "CRRoot2");
                project.CrScaffold.WorkRoot = second;
                Directory.CreateDirectory(Path.Combine(vault, "_work", "WorkspaceLauncher"));
                File.WriteAllText(Path.Combine(vault, "_work", "WorkspaceLauncher", "CRB1.20261220.md"), "existing");
                CrScaffoldResult dupReg = CrScaffoldService.Create(project, new CrScaffoldRequest
                {
                    Number = "B1",
                    Date = new DateTime(2026, 12, 20),
                    RegisterToPersonalNote = true,
                    PersonalNoteVaultPath = vault
                });
                Assert.True(dupReg.Success);
                Assert.Contains(dupReg.Warnings, w => w.Contains("未覆盖"));
                Assert.Equal("existing", File.ReadAllText(Path.Combine(vault, "_work", "WorkspaceLauncher", "CRB1.20261220.md")));
            }
            finally
            {
                SafeDelete(tempRoot);
            }
        }

        [Fact]
        public void EdgeProfileCatalog_ReadsProfilesFromLocalState_AndWarnsOnMissingOrBroken()
        {
            string tempDir = NewTempDir();
            try
            {
                File.WriteAllText(Path.Combine(tempDir, "Local State"),
                    "{\"profile\":{\"info_cache\":{\"Default\":{\"name\":\"默认\"},\"Profile 1\":{\"name\":\"Carlsberg Prod\"},\"..\":{\"name\":\"bad\"}}}}");

                IReadOnlyList<EdgeProfileInfo> profiles = EdgeProfileCatalog.ReadProfiles(tempDir, out string warning);

                Assert.Equal(string.Empty, warning);
                Assert.Equal(2, profiles.Count);
                Assert.Equal("Default", profiles[0].DirectoryName);
                Assert.Equal("默认", profiles[0].DisplayName);
                Assert.Equal("Profile 1", profiles[1].DirectoryName);
                Assert.Contains("Carlsberg Prod", profiles[1].DisplayText);
            }
            finally
            {
                SafeDelete(tempDir);
            }

            string missing = Path.Combine(Path.GetTempPath(), "wl-missing-" + Guid.NewGuid().ToString("N"));
            Assert.Empty(EdgeProfileCatalog.ReadProfiles(missing, out string missingWarning));
            Assert.Contains("未找到", missingWarning);

            string brokenDir = NewTempDir();
            try
            {
                File.WriteAllText(Path.Combine(brokenDir, "Local State"), "{not-json");
                Assert.Empty(EdgeProfileCatalog.ReadProfiles(brokenDir, out string brokenWarning));
                Assert.Contains("解析", brokenWarning);
            }
            finally
            {
                SafeDelete(brokenDir);
            }
        }

        [Fact]
        public async Task ConnectivityProbe_ReportsDnsAndTcp_WithInjectedResolverAndConnector()
        {
            var calls = new List<string>();
            ConnectivityResult ok = await ConnectivityProbe.ProbeAsync(
                "example.invalid",
                443,
                TimeSpan.FromMilliseconds(500),
                resolver: (host, ct) => Task.FromResult(new[] { IPAddress.Parse("127.0.0.1"), IPAddress.Parse("::1") }),
                connector: (host, port, timeout, ct) =>
                {
                    calls.Add($"{host}:{port}");
                    return Task.CompletedTask;
                });

            Assert.True(ok.DnsOk);
            Assert.True(ok.TcpOk);
            Assert.Equal(string.Empty, ok.Error);
            Assert.Equal(2, ok.DnsAddresses.Count);
            Assert.Equal(new[] { "example.invalid:443" }, calls.ToArray());
            Assert.Contains("DNS ✓", ok.DnsSummary);
            Assert.Contains("TCP 443 ✓", ok.TcpSummary);

            int connectCalls = 0;
            ConnectivityResult dnsFail = await ConnectivityProbe.ProbeAsync(
                "bad.invalid",
                443,
                TimeSpan.FromMilliseconds(500),
                resolver: (host, ct) => throw new SocketException((int)SocketError.HostNotFound),
                connector: (host, port, timeout, ct) => { connectCalls++; return Task.CompletedTask; });

            Assert.False(dnsFail.DnsOk);
            Assert.False(dnsFail.TcpOk);
            Assert.Equal(0, connectCalls);
            Assert.Contains("DNS 解析失败", dnsFail.Error);
            Assert.Contains("未探测", dnsFail.TcpSummary);

            ConnectivityResult tcpFail = await ConnectivityProbe.ProbeAsync(
                "tcpfail.invalid",
                8443,
                TimeSpan.FromMilliseconds(500),
                resolver: (host, ct) => Task.FromResult(new[] { IPAddress.Loopback }),
                connector: (host, port, timeout, ct) => throw new TimeoutException("timed out"));

            Assert.True(tcpFail.DnsOk);
            Assert.False(tcpFail.TcpOk);
            Assert.Contains("TCP 8443 连接失败", tcpFail.Error);

            ConnectivityResult canceled = await ConnectivityProbe.ProbeAsync(
                "slow.invalid",
                443,
                TimeSpan.FromMilliseconds(50),
                resolver: (host, ct) => Task.FromResult(new[] { IPAddress.Loopback }),
                connector: (host, port, timeout, ct) => throw new OperationCanceledException());

            Assert.True(canceled.DnsOk);
            Assert.False(canceled.TcpOk);
            Assert.Contains("超时", canceled.Error);
        }

        [Fact]
        public void ConnectivityProbe_ExtractsUniqueHostsAndPortsFromTestUrls()
        {
            ProjectConfig project = NewProjectWithChildren();
            project.TestUrls.Add(new UrlEntry { Label = "重复主机", Url = "https://a.example.invalid/other" });
            project.TestUrls.Add(new UrlEntry { Label = "HTTP", Url = "http://c.example.invalid/home" });

            IReadOnlyList<ConnectivityTarget> targets = ConnectivityProbe.ExtractTargets(project);

            Assert.Equal(3, targets.Count);
            Assert.Equal("a.example.invalid", targets[0].Host);
            Assert.Equal(443, targets[0].Port);
            Assert.Equal("b.example.invalid", targets[1].Host);
            Assert.Equal("c.example.invalid", targets[2].Host);
            Assert.Equal(80, targets[2].Port);
        }

        [Fact]
        public void ToolboxIntegration_BuildsWorkIndexTerminalWithSafeArgs_AndFindsNoteDirectory()
        {
            string tempDir = NewTempDir();
            try
            {
                string wiCmd = Path.Combine(tempDir, "wi.cmd");
                File.WriteAllText(wiCmd, "@echo off");
                ProjectConfig project = NewProjectWithChildren();

                bool ok = ToolboxIntegration.TryBuildWorkIndexTerminal(project, wiCmd, out System.Diagnostics.ProcessStartInfo psi, out string error);
                Assert.True(ok, error);
                Assert.EndsWith("cmd.exe", psi.FileName, StringComparison.OrdinalIgnoreCase);
                Assert.True(psi.UseShellExecute);
                Assert.Contains($"\"{wiCmd}\" search --project \"ccp\"", psi.Arguments);

                string viaPath = ToolboxIntegration.ResolveWorkIndexCommand(string.Empty, tempDir + ";C:\\NoSuchDir");
                Assert.Equal(Path.GetFullPath(wiCmd), viaPath);

                Assert.False(ToolboxIntegration.TryBuildWorkIndexTerminal(project, Path.Combine(tempDir, "missing.cmd"), out _, out string missingErr));
                Assert.Contains("不存在", missingErr);

                project.WorkIndexProject = "bad&proj";
                Assert.False(ToolboxIntegration.TryBuildWorkIndexTerminal(project, wiCmd, out _, out string unsafeErr));
                Assert.Contains("不安全", unsafeErr);
                project.WorkIndexProject = string.Empty;
                Assert.Equal("ccp", ToolboxIntegration.ResolveWorkIndexProjectName(project));

                // Obsidian 库目录解析（读取 obsidian.json）
                string vaultDir = Path.Combine(tempDir, "MyVault");
                Directory.CreateDirectory(vaultDir);
                string obsidianConfig = Path.Combine(tempDir, "obsidian.json");
                string escapedVault = vaultDir.Replace("\\", "\\\\");
                File.WriteAllText(obsidianConfig, "{\"vaults\":{\"v1\":{\"path\":\"" + escapedVault + "\"}}}");
                project.Note = new NoteConfig { Id = "n1", Type = "obsidian", Vault = "MyVault", Path = "CCP/Note.md" };
                Assert.Equal(vaultDir, ToolboxIntegration.ResolveNoteDirectory(project, obsidianConfig));

                // 项目目录下存在 Note.*.txt 时返回该目录
                string projectDir = Path.Combine(tempDir, "Proj");
                Directory.CreateDirectory(projectDir);
                File.WriteAllText(Path.Combine(projectDir, "Note.ccp.txt"), "note");
                project.Note = new NoteConfig { Id = "n1", Type = "file", Path = Path.Combine(tempDir, "missing.md") };
                project.Folders = new List<FolderEntry> { new FolderEntry { Id = "f1", Label = "项目根", Path = projectDir } };
                Assert.Equal(projectDir, ToolboxIntegration.ResolveNoteDirectory(project, obsidianConfig));
            }
            finally
            {
                SafeDelete(tempDir);
            }
        }

        [Fact]
        public void ToolboxIntegration_ResolvesEdgeIconFusionExecutable()
        {
            string tempDir = NewTempDir();
            try
            {
                string exe = Path.Combine(tempDir, "EdgeIconFusion.exe");
                File.WriteAllBytes(exe, new byte[] { 0x4D, 0x5A });
                Assert.Equal(Path.GetFullPath(exe), ToolboxIntegration.ResolveEdgeIconFusionExecutable(exe, null));
                Assert.Null(ToolboxIntegration.ResolveEdgeIconFusionExecutable(Path.Combine(tempDir, "missing.exe"), null));
                Assert.Equal(Path.GetFullPath(exe), ToolboxIntegration.ResolveEdgeIconFusionExecutable(string.Empty, tempDir));
                Assert.Equal(Path.GetFullPath(exe), ToolboxIntegration.ResolveEdgeIconFusionExecutable("  ", null, tempDir, tempDir));
                string emptyDataDir = Path.Combine(tempDir, "empty-data");
                Directory.CreateDirectory(emptyDataDir);
                Assert.Null(ToolboxIntegration.ResolveEdgeIconFusionExecutable(string.Empty, emptyDataDir, @"C:\NoSuchDir", emptyDataDir));
            }
            finally
            {
                SafeDelete(tempDir);
            }
        }
    }
}
