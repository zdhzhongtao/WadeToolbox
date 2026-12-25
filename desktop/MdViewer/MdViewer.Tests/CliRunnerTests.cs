using System;
using System.IO;
using System.Text.Json;
using MdViewer.Cli;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class CliRunnerTests
    {
        private static (int Code, string StdOut, string StdErr) Invoke(string dataDir, params string[] args)
        {
            var outW = new StringWriter();
            var errW = new StringWriter();
            int code = CliRunner.Run(args, outW, errW, dataDirOverride: dataDir);
            return (code, outW.ToString(), errW.ToString());
        }

        [Fact]
        public void Help和Version以及非法参数退出码准确()
        {
            using (var dir = new TempDir())
            {
                var help = Invoke(dir.Path, "--help");
                Assert.Equal(CliRunner.ExitOk, help.Code);
                Assert.Contains("MdViewer.Cli", help.StdOut);

                var ver = Invoke(dir.Path, "--version");
                Assert.Equal(CliRunner.ExitOk, ver.Code);
                Assert.Contains("MdViewer.Cli", ver.StdOut);

                var bad = Invoke(dir.Path, "unknown-subcmd");
                Assert.Equal(CliRunner.ExitError, bad.Code);
                Assert.Contains("未知子命令", bad.StdErr);

                var missing = Invoke(dir.Path, "outline", Path.Combine(dir.Path, "missing.md"), "--json");
                Assert.Equal(CliRunner.ExitError, missing.Code);
            }
        }

        [Fact]
        public void Search与Outline与Tasks与Notes输出合法JSON且退出码准确()
        {
            using (var dir = new TempDir())
            {
                string dataDir = Path.Combine(dir.Path, "appdata");
                string vault = Path.Combine(dir.Path, "vault");
                Directory.CreateDirectory(dataDir);
                Directory.CreateDirectory(vault);

                string docPath = Path.Combine(vault, "plan.md");
                File.WriteAllText(docPath,
                    "---\ntitle: 演进计划\ntags: [cli, roadmap]\n---\n\n# 总体设计\n\n## 核心模块\n\n支持离线增量检索。\n- [ ] 实现 CLI\n- [x] 完成索引\n");

                // 写入 settings.json 让 CLI 零 --root 自动发现书库
                var settings = new AppSettings();
                settings.FolderRoots.Add(vault);
                SettingsStore.Save(dataDir, settings);

                // 1. search 命中 (退出码 0)
                var sHit = Invoke(dataDir, "search", "增量检索", "--json");
                Assert.Equal(CliRunner.ExitOk, sHit.Code);
                using (var doc = JsonDocument.Parse(sHit.StdOut))
                {
                    Assert.Equal(1, doc.RootElement.GetProperty("count").GetInt32());
                    Assert.Equal("演进计划", doc.RootElement.GetProperty("results")[0].GetProperty("title").GetString());
                }

                // 2. search 无命中 (退出码 2)
                var sMiss = Invoke(dataDir, "search", "NonExistentKeywordXYZ", "--json");
                Assert.Equal(CliRunner.ExitNoMatch, sMiss.Code);

                // 3. outline
                var outline = Invoke(dataDir, "outline", docPath, "--json");
                Assert.Equal(CliRunner.ExitOk, outline.Code);
                using (var doc = JsonDocument.Parse(outline.StdOut))
                {
                    Assert.Equal("演进计划", doc.RootElement.GetProperty("frontMatter").GetProperty("title").GetString());
                    Assert.Equal(2, doc.RootElement.GetProperty("headings").GetArrayLength());
                    Assert.True(doc.RootElement.GetProperty("stats").GetProperty("words").GetInt32() > 0);
                }

                // 4. tasks open / done / all
                var tOpen = Invoke(dataDir, "tasks", "--status", "open", "--json");
                Assert.Equal(CliRunner.ExitOk, tOpen.Code);
                using (var doc = JsonDocument.Parse(tOpen.StdOut))
                {
                    Assert.Equal(1, doc.RootElement.GetProperty("count").GetInt32());
                    Assert.Equal("实现 CLI", doc.RootElement.GetProperty("tasks")[0].GetProperty("text").GetString());
                }

                var tDone = Invoke(dataDir, "tasks", "--status", "done", "--json");
                Assert.Equal(CliRunner.ExitOk, tDone.Code);
                using (var doc = JsonDocument.Parse(tDone.StdOut))
                {
                    Assert.Equal(1, doc.RootElement.GetProperty("count").GetInt32());
                    Assert.Equal("完成索引", doc.RootElement.GetProperty("tasks")[0].GetProperty("text").GetString());
                }

                // 5. notes 空返回 2，有笔记返回 0
                var nEmpty = Invoke(dataDir, "notes", "--json");
                Assert.Equal(CliRunner.ExitNoMatch, nEmpty.Code);

                var nb = new NoteBook();
                nb.Bookmarks.Add(new Bookmark { Path = docPath, Label = "重点章节", ScrollRatio = 0.3 });
                NoteStore.Save(dataDir, nb);

                var nHit = Invoke(dataDir, "notes", docPath, "--json");
                Assert.Equal(CliRunner.ExitOk, nHit.Code);
                using (var doc = JsonDocument.Parse(nHit.StdOut))
                {
                    Assert.Equal(1, doc.RootElement.GetProperty("bookmarkCount").GetInt32());
                }
            }
        }

        [Fact]
        public void Convert与Export离线产出Markdown与HTML与DOCX()
        {
            using (var dir = new TempDir())
            {
                string csv = dir.File("table.csv", "A,B\n1,2\n");
                var convJson = Invoke(dir.Path, "convert", csv, "--json");
                Assert.Equal(CliRunner.ExitOk, convJson.Code);
                using (var doc = JsonDocument.Parse(convJson.StdOut))
                {
                    Assert.True(doc.RootElement.GetProperty("success").GetBoolean());
                    Assert.Contains("| A | B |", doc.RootElement.GetProperty("markdown").GetString());
                }

                string outMd = Path.Combine(dir.Path, "out.md");
                var convFile = Invoke(dir.Path, "convert", csv, "-o", outMd);
                Assert.Equal(CliRunner.ExitOk, convFile.Code);
                Assert.True(File.Exists(outMd));

                string outHtml = Path.Combine(dir.Path, "out.html");
                var expHtml = Invoke(dir.Path, "export", outMd, "--format", "html", "-o", outHtml);
                Assert.Equal(CliRunner.ExitOk, expHtml.Code);
                Assert.True(File.Exists(outHtml));
                Assert.Contains("<table", File.ReadAllText(outHtml));

                string outDocx = Path.Combine(dir.Path, "out.docx");
                var expDocx = Invoke(dir.Path, "export", outMd, "--format", "docx", "-o", outDocx);
                Assert.Equal(CliRunner.ExitOk, expDocx.Code);
                Assert.True(File.Exists(outDocx));
                Assert.True(new FileInfo(outDocx).Length > 200);
            }
        }
    }
}
