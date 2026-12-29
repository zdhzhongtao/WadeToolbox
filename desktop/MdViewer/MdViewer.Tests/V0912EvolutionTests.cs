using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using MdViewer.Core;
using MdViewer.Core.Importers;

namespace MdViewer.Tests
{
    /// <summary>v0.9.12 演进 Plan（阶段 0 / 1 / 2 / 3）核心单测。</summary>
    public class V0912EvolutionTests
    {
        // ── 0.1 粘贴图片保存链接断裂回归 ──
        [Fact]
        public void ReplaceAssetLinks兼容尖括号与普通写法及含空格括号文件名()
        {
            var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
            {
                ["assets/paste-1.png"] = "我的 笔记 (1).assets/paste-1.png",
                ["assets/paste-2.jpg"] = "note.assets/paste-2.jpg"
            };
            string md = "![图1](<assets/paste-1.png>)\n![图2](assets/paste-1.png)\n<img src=\"assets/paste-2.jpg\" />\n<img src='assets/paste-2.jpg' />";
            string replaced = ImageStore.ReplaceAssetLinks(md, map);

            Assert.Contains("![图1](<我的 笔记 (1).assets/paste-1.png>)", replaced);
            Assert.Contains("![图2](<我的 笔记 (1).assets/paste-1.png>)", replaced);
            Assert.Contains("<img src=\"note.assets/paste-2.jpg\" />", replaced);
            Assert.Contains("<img src='note.assets/paste-2.jpg' />", replaced);
            Assert.DoesNotContain("assets/paste-1.png", replaced.Replace("我的 笔记 (1).assets/paste-1.png", string.Empty));
        }

        // ── 0.2 UpdateChecker SHA-256 校验 ──
        [Fact]
        public void UpdateChecker解析并校验SHA256侧车文件()
        {
            using (var dir = new TempDir())
            {
                string file = dir.File("MdViewer-Setup-0.9.12.exe", "hello-installer-bytes");
                string expected = UpdateChecker.ComputeSha256Hex(file);
                Assert.Equal(64, expected.Length);

                string sidecar = expected + "  MdViewer-Setup-0.9.12.exe\n";
                Assert.True(UpdateChecker.TryParseSha256Text(sidecar, "MdViewer-Setup-0.9.12.exe", out string parsed));
                Assert.Equal(expected, parsed);
                Assert.True(UpdateChecker.VerifyFileSha256(file, parsed));
                Assert.False(UpdateChecker.VerifyFileSha256(file, new string('0', 64)));
                Assert.False(UpdateChecker.TryParseSha256Text("not-a-hash", "a.exe", out _));
            }
        }

        // ── 0.2 MarkItDownBridge 防 cmd 元字符注入 ──
        [Theory]
        [InlineData(@"C:\docs\a&b.pdf", true)]
        [InlineData(@"C:\docs\a|calc.pdf", true)]
        [InlineData(@"C:\docs\%TEMP%.pdf", true)]
        [InlineData(@"C:\docs\normal file (1).pdf", true)]
        [InlineData(@"C:\docs\report_2026-12.pdf", false)]
        public void MarkItDownBridge检测cmd元字符(string path, bool expected)
        {
            Assert.Equal(expected, MarkItDownBridge.ContainsCmdMetacharacters(path));
        }

        [Fact]
        public void MarkItDownBridge命中批处理脚本且路径含元字符时拒绝执行()
        {
            using (var dir = new TempDir())
            {
                string bat = dir.File("fake-markitdown.cmd", "@echo off\necho SHOULD_NOT_RUN");
                string riskyPdf = dir.File("evil&calc.pdf", "dummy");
                var res = MarkItDownBridge.ConvertFile(riskyPdf, bat);
                Assert.False(res.Success);
                Assert.Contains("批处理脚本", res.Error);
            }
        }

        // ── 0.3 UpdateChecker 同时给出 Inno 安装包与 .sha256 地址 ──
        [Fact]
        public void atom通道同时生成安装包与sha256侧车地址()
        {
            const string xml = @"<feed xmlns=""http://www.w3.org/2005/Atom"">
  <entry>
    <id>tag:github.com,2008:Repository/1/mdviewer-v0.9.12</id>
    <updated>2026-12-29T00:00:00Z</updated>
    <title>mdviewer-v0.9.12</title>
  </entry>
</feed>";
            var res = UpdateChecker.PickFromAtom(xml, "zdhzhongtao/WadeToolbox", "0.9.11", "MdViewer");
            Assert.True(res.HasUpdate);
            Assert.Equal("MdViewer-Setup-0.9.12.exe", res.InstallerAssetName);
            Assert.EndsWith("/MdViewer-Setup-0.9.12.exe", res.InstallerAssetUrl);
            Assert.EndsWith("/MdViewer-Setup-0.9.12.exe.sha256", res.InstallerSha256Url);
            Assert.EndsWith("/MdViewer-0.9.12-portable.exe.sha256", res.Sha256Url);
        }

        // ── 1.2 快捷键注册表分层与让位策略 ──
        [Fact]
        public void 快捷键注册表区分作用域且编辑态主动让位()
        {
            Assert.Contains(ShortcutRegistry.All, s => s.Scope == ShortcutScope.App);
            Assert.Contains(ShortcutRegistry.All, s => s.Scope == ShortcutScope.Editor);
            Assert.Contains(ShortcutRegistry.All, s => s.Scope == ShortcutScope.Global);

            // Ctrl+K 在阅读态是文档快切；编辑态（开启插入链接）让给编辑器
            Assert.Equal("quickSwitch", ShortcutRegistry.TryMatchApp(0x4B, true, false, false, isEditing: false, isIr: false, editCtrlKInsertsLink: true));
            Assert.Null(ShortcutRegistry.TryMatchApp(0x4B, true, false, false, isEditing: true, isIr: false, editCtrlKInsertsLink: true));
            Assert.Equal("quickSwitch", ShortcutRegistry.TryMatchApp(0x4B, true, false, false, isEditing: true, isIr: false, editCtrlKInsertsLink: false));

            // Ctrl+1 阅读态切标签；编辑态让给标题级别；Alt+1 全模式切标签
            Assert.Equal("tab:0", ShortcutRegistry.TryMatchApp(0x31, true, false, false, isEditing: false, isIr: false));
            Assert.Null(ShortcutRegistry.TryMatchApp(0x31, true, false, false, isEditing: true, isIr: false));
            Assert.Equal("tab:0", ShortcutRegistry.TryMatchApp(0x31, false, false, true, isEditing: true, isIr: true));

            // 全局热键解析拒绝单键无修饰
            Assert.False(ShortcutRegistry.TryParseHotkey("M", out _));
            Assert.True(ShortcutRegistry.TryParseHotkey("ctrl+alt+shift+m", out HotkeySpec spec));
            Assert.Equal("Ctrl+Shift+Alt+M", spec.Normalized);
        }

        // ── 2.1 TaskListToggler 严格围栏闭合校验 ──
        [Fact]
        public void TaskListToggler忽略带info字符串的伪闭围栏()
        {
            string md = "```md\n``` closed?\n- [ ] code-inside\n```\n- [ ] real-task\n";
            string next = TaskListToggler.Toggle(md, 0, out bool changed, out bool newChecked);
            Assert.True(changed);
            Assert.True(newChecked);
            Assert.Contains("- [ ] code-inside", next);
            Assert.Contains("- [x] real-task", next);
        }

        // ── 2.1 WorkspaceIndex 并发与释放 ──
        [Fact]
        public async Task WorkspaceIndex并发刷新安全且可正常Dispose()
        {
            using (var dir = new TempDir())
            {
                dir.File("a.md", "# A\n- [ ] t1\n");
                dir.File("b.md", "# B\n#tag1\n");
                using (var idx = new WorkspaceIndex(Path.Combine(dir.Path, "idx.json")))
                {
                    var tasks = new[]
                    {
                        idx.BuildOrRefreshAsync(new[] { dir.Path }),
                        idx.BuildOrRefreshAsync(new[] { dir.Path })
                    };
                    await Task.WhenAll(tasks);
                    Assert.Equal(2, idx.DocumentCount);
                }
            }
        }

        // ── 2.3 配置损坏诊断 + 崩溃草稿恢复存储 ──
        [Fact]
        public void SettingsStore遇到损坏JSON时产出诊断告警()
        {
            using (var dir = new TempDir())
            {
                File.WriteAllText(SettingsStore.PathIn(dir.Path), "{broken json!!");
                var loaded = SettingsStore.LoadWithDiagnostics(dir.Path, out string warning);
                Assert.NotNull(loaded);
                Assert.NotNull(warning);
                Assert.Contains("损坏", warning);
            }
        }

        [Fact]
        public void DraftRecoveryStore可存取列出与清理未保存草稿()
        {
            using (var dir = new TempDir())
            {
                string key = DraftRecoveryStore.KeyFor(@"C:\docs\demo.md", "d1");
                DraftRecoveryStore.SaveDraft(dir.Path, key, @"C:\docs\demo.md", false, "demo.md", "# 崩溃前内容", "# 原文");
                var list = DraftRecoveryStore.ListPending(dir.Path);
                Assert.Single(list);
                Assert.Equal("# 崩溃前内容", list[0].Content);

                DraftRecoveryStore.RemoveDraft(dir.Path, key);
                Assert.Empty(DraftRecoveryStore.ListPending(dir.Path));
            }
        }

        // ── 3.1 / 3.2 可选图表检测与 PDF 计划 ──
        [Fact]
        public void MarkdownRenderer识别PlantUML与VegaLite()
        {
            var r = MarkdownRenderer.Render("```plantuml\n@startuml\n@enduml\n```\n\n```vega-lite\n{}\n```");
            Assert.True(r.HasPlantUml);
            Assert.True(r.HasVegaLite);
        }

        [Fact]
        public void PdfExportPlan正确计算纸张方向与边距()
        {
            var s = PdfExportPlan.Resolve(new PdfExportOptions
            {
                PaperSize = PdfPaperSize.Letter,
                Orientation = PdfOrientationMode.Auto,
                Margins = PdfMarginPreset.Compact,
                HeaderFooter = true,
                KeepTheme = true
            }, wideMode: true);
            Assert.Equal(8.5, s.PageWidthInches);
            Assert.Equal(11.0, s.PageHeightInches);
            Assert.True(s.Landscape);
            Assert.True(s.ShouldPrintHeaderAndFooter);
            Assert.True(s.KeepTheme);
            Assert.True(s.MarginInches < 0.35);
        }
    }
}
