using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using MdViewer.Core;
using MdViewer.Core.Importers;

namespace MdViewer.Cli
{
    public static class Program
    {
        public static int Main(string[] args)
        {
            Console.OutputEncoding = new UTF8Encoding(false);
            return CliRunner.Run(args, Console.Out, Console.Error);
        }
    }

    /// <summary>
    /// MdViewer.Cli 命令分发器（纯 net10.0，零 WPF 依赖）。
    /// 退出码约定：0 = 成功，1 = 参数或运行错误，2 = 查询无命中结果。
    /// </summary>
    public static class CliRunner
    {
        public const int ExitOk = 0;
        public const int ExitError = 1;
        public const int ExitNoMatch = 2;

        private static readonly JsonSerializerOptions JsonOpts = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
        };

        public static string VersionText
        {
            get
            {
                var v = typeof(CliRunner).Assembly.GetName().Version ?? new Version(0, 9, 9);
                return string.Format("{0}.{1}.{2}", v.Major, v.Minor, Math.Max(0, v.Build));
            }
        }

        public static int Run(string[] args, TextWriter stdout, TextWriter stderr, string dataDirOverride = null)
        {
            stdout = stdout ?? TextWriter.Null;
            stderr = stderr ?? TextWriter.Null;

            if (args == null || args.Length == 0)
            {
                PrintHelp(stdout);
                return ExitOk;
            }

            string cmd = (args[0] ?? string.Empty).Trim().ToLowerInvariant();
            if (cmd == "-h" || cmd == "--help" || cmd == "help")
            {
                PrintHelp(stdout);
                return ExitOk;
            }
            if (cmd == "-v" || cmd == "--version" || cmd == "version")
            {
                stdout.WriteLine("MdViewer.Cli " + VersionText);
                return ExitOk;
            }

            string dataDir = ResolveDataDir(dataDirOverride);

            try
            {
                switch (cmd)
                {
                    case "search":
                        return RunSearch(args, dataDir, stdout, stderr);
                    case "outline":
                        return RunOutline(args, stdout, stderr);
                    case "tasks":
                        return RunTasks(args, dataDir, stdout, stderr);
                    case "notes":
                        return RunNotes(args, dataDir, stdout, stderr);
                    case "convert":
                        return RunConvert(args, dataDir, stdout, stderr);
                    case "export":
                        return RunExport(args, stdout, stderr);
                    default:
                        stderr.WriteLine("未知子命令：" + args[0] + "（运行 --help 查看帮助）");
                        return ExitError;
                }
            }
            catch (Exception ex)
            {
                stderr.WriteLine("执行失败：" + ex.Message);
                return ExitError;
            }
        }

        private static string ResolveDataDir(string overrideDir)
        {
            if (!string.IsNullOrWhiteSpace(overrideDir)) return Path.GetFullPath(overrideDir);
            string env = Environment.GetEnvironmentVariable("MDVIEWER_DATA_DIR");
            if (!string.IsNullOrWhiteSpace(env)) return Path.GetFullPath(env.Trim());
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "MdViewer");
        }

        private static List<string> ResolveRoots(List<string> cliRoots, string dataDir)
        {
            if (cliRoots != null && cliRoots.Count > 0)
            {
                return cliRoots
                    .Where(r => !string.IsNullOrWhiteSpace(r))
                    .Select(r => Path.GetFullPath(r.Trim().Trim('"')))
                    .Where(Directory.Exists)
                    .Distinct(StringComparer.OrdinalIgnoreCase)
                    .ToList();
            }

            var settings = SettingsStore.Load(dataDir);
            var list = new List<string>();
            if (settings.FolderRoots != null)
            {
                foreach (string r in settings.FolderRoots)
                {
                    if (!string.IsNullOrWhiteSpace(r) && Directory.Exists(r))
                        list.Add(Path.GetFullPath(r));
                }
            }
            if (list.Count == 0 && !string.IsNullOrWhiteSpace(settings.FolderRoot) && Directory.Exists(settings.FolderRoot))
                list.Add(Path.GetFullPath(settings.FolderRoot));
            return list;
        }

        private static int RunSearch(string[] args, string dataDir, TextWriter stdout, TextWriter stderr)
        {
            var roots = new List<string>();
            var queryParts = new List<string>();
            string tag = null;
            int limit = 50;
            bool json = false;

            for (int i = 1; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--json") json = true;
                else if (a == "--root" && i + 1 < args.Length) roots.Add(args[++i]);
                else if (a == "--tag" && i + 1 < args.Length) tag = args[++i];
                else if (a == "--limit" && i + 1 < args.Length && int.TryParse(args[++i], out int lim) && lim > 0) limit = lim;
                else if (!a.StartsWith("-", StringComparison.Ordinal)) queryParts.Add(a);
                else { stderr.WriteLine("不支持的参数：" + a); return ExitError; }
            }

            string query = string.Join(" ", queryParts).Trim();
            if (query.Length == 0 && string.IsNullOrWhiteSpace(tag))
            {
                stderr.WriteLine("用法：MdViewer.Cli search <query> [--root <dir>] [--tag <tag>] [--limit 50] [--json]");
                return ExitError;
            }

            var effectiveRoots = ResolveRoots(roots, dataDir);
            if (effectiveRoots.Count == 0)
            {
                stderr.WriteLine("未指定 --root 且 MdViewer 配置中无有效书库目录。");
                return ExitError;
            }

            var index = new WorkspaceIndex();
            index.BuildOrRefresh(effectiveRoots);
            var hits = index.Search(query, new WorkspaceSearchOptions
            {
                Tag = tag,
                Limit = limit
            });

            if (json)
            {
                stdout.WriteLine(JsonSerializer.Serialize(new
                {
                    query,
                    tag,
                    count = hits.Count,
                    results = hits.Select(h => new
                    {
                        path = h.Path,
                        relativePath = h.RelativePath,
                        title = h.Title,
                        score = h.Score,
                        snippet = h.Snippet,
                        tags = h.Tags
                    })
                }, JsonOpts));
            }
            else
            {
                foreach (var h in hits)
                {
                    stdout.WriteLine(string.Format("[{0}] {1}  ({2})", h.Score, h.Title, h.Path));
                    if (!string.IsNullOrWhiteSpace(h.Snippet))
                        stdout.WriteLine("    " + h.Snippet);
                }
            }

            return hits.Count > 0 ? ExitOk : ExitNoMatch;
        }

        private static int RunOutline(string[] args, TextWriter stdout, TextWriter stderr)
        {
            string file = null;
            bool json = false;
            int maxLevel = 6;

            for (int i = 1; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--json") json = true;
                else if (a == "--max-level" && i + 1 < args.Length && int.TryParse(args[++i], out int lvl) && lvl >= 1 && lvl <= 6) maxLevel = lvl;
                else if (!a.StartsWith("-", StringComparison.Ordinal) && file == null) file = a;
                else { stderr.WriteLine("不支持的参数：" + a); return ExitError; }
            }

            if (string.IsNullOrWhiteSpace(file))
            {
                stderr.WriteLine("用法：MdViewer.Cli outline <file> [--json]");
                return ExitError;
            }

            string full = Path.GetFullPath(file.Trim().Trim('"'));
            if (!File.Exists(full))
            {
                stderr.WriteLine("文件不存在：" + full);
                return ExitError;
            }

            string text = TextLoader.ReadAllText(full);
            RenderedMarkdown doc = MarkdownRenderer.Render(text, false, maxLevel);

            if (json)
            {
                stdout.WriteLine(JsonSerializer.Serialize(new
                {
                    path = full,
                    frontMatter = doc.FrontMatter != null && doc.FrontMatter.Found
                        ? new { title = doc.FrontMatter.Title, tags = doc.FrontMatter.Tags, values = doc.FrontMatter.Values }
                        : null,
                    stats = doc.Stats == null ? null : new
                    {
                        words = doc.Stats.Words,
                        cjkChars = doc.Stats.CjkChars,
                        latinWords = doc.Stats.LatinWords,
                        characters = doc.Stats.Characters,
                        lines = doc.Stats.Lines,
                        paragraphs = doc.Stats.Paragraphs,
                        codeBlocks = doc.Stats.CodeBlocks,
                        minutes = doc.Stats.Minutes
                    },
                    headings = (doc.Toc ?? new List<TocItem>()).Select(h => new
                    {
                        level = h.Level,
                        id = h.Id,
                        text = h.Text
                    })
                }, JsonOpts));
            }
            else
            {
                if (doc.FrontMatter != null && doc.FrontMatter.Found && !string.IsNullOrWhiteSpace(doc.FrontMatter.Title))
                    stdout.WriteLine("Title: " + doc.FrontMatter.Title);
                if (doc.Stats != null)
                    stdout.WriteLine("Stats: " + doc.Stats.Summary);
                foreach (var h in doc.Toc ?? new List<TocItem>())
                    stdout.WriteLine(new string(' ', Math.Max(0, h.Level - 1) * 2) + "- " + h.Text + " (#" + h.Id + ")");
            }

            return ExitOk;
        }

        private static int RunTasks(string[] args, string dataDir, TextWriter stdout, TextWriter stderr)
        {
            var roots = new List<string>();
            string status = "open";
            int limit = 500;
            bool json = false;

            for (int i = 1; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--json") json = true;
                else if (a == "--root" && i + 1 < args.Length) roots.Add(args[++i]);
                else if (a == "--status" && i + 1 < args.Length) status = args[++i].Trim().ToLowerInvariant();
                else if (a == "--limit" && i + 1 < args.Length && int.TryParse(args[++i], out int lim) && lim > 0) limit = lim;
                else { stderr.WriteLine("不支持的参数：" + a); return ExitError; }
            }

            if (status != "open" && status != "done" && status != "all")
            {
                stderr.WriteLine("--status 仅支持 open | done | all");
                return ExitError;
            }

            var effectiveRoots = ResolveRoots(roots, dataDir);
            if (effectiveRoots.Count == 0)
            {
                stderr.WriteLine("未指定 --root 且 MdViewer 配置中无有效书库目录。");
                return ExitError;
            }

            var index = new WorkspaceIndex();
            index.BuildOrRefresh(effectiveRoots);
            var tasks = index.GetAllTasks(new WorkspaceTaskFilter { Status = status, Limit = limit });

            if (json)
            {
                stdout.WriteLine(JsonSerializer.Serialize(new
                {
                    status,
                    count = tasks.Count,
                    tasks = tasks.Select(t => new
                    {
                        path = t.Path,
                        relativePath = t.RelativePath,
                        line = t.Line,
                        taskIndex = t.TaskIndex,
                        done = t.Done,
                        text = t.Text
                    })
                }, JsonOpts));
            }
            else
            {
                foreach (var t in tasks)
                    stdout.WriteLine(string.Format("[{0}] {1}:{2}  {3}", t.Done ? "x" : " ", t.RelativePath, t.Line, t.Text));
            }

            return tasks.Count > 0 ? ExitOk : ExitNoMatch;
        }

        private static int RunNotes(string[] args, string dataDir, TextWriter stdout, TextWriter stderr)
        {
            string filterFile = null;
            bool json = false;

            for (int i = 1; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--json") json = true;
                else if (!a.StartsWith("-", StringComparison.Ordinal) && filterFile == null) filterFile = Path.GetFullPath(a.Trim().Trim('"'));
                else { stderr.WriteLine("不支持的参数：" + a); return ExitError; }
            }

            NoteBook book = NoteStore.Load(dataDir);
            var bookmarks = new List<Bookmark>();
            var annotations = new List<Annotation>();

            if (book != null)
            {
                if (book.Bookmarks != null)
                {
                    foreach (var b in book.Bookmarks)
                    {
                        if (filterFile == null || NoteStore.SamePath(b.Path, filterFile))
                            bookmarks.Add(b);
                    }
                }
                if (book.Annotations != null)
                {
                    foreach (var an in book.Annotations)
                    {
                        if (filterFile == null || NoteStore.SamePath(an.Path, filterFile))
                            annotations.Add(an);
                    }
                }
            }

            bool hasAny = bookmarks.Count > 0 || annotations.Count > 0;
            if (json)
            {
                stdout.WriteLine(JsonSerializer.Serialize(new
                {
                    file = filterFile,
                    bookmarkCount = bookmarks.Count,
                    annotationCount = annotations.Count,
                    bookmarks,
                    annotations
                }, JsonOpts));
            }
            else
            {
                foreach (var b in bookmarks)
                    stdout.WriteLine(string.Format("[书签] {0}  {1}", b.Label, b.Path));
                foreach (var an in annotations)
                    stdout.WriteLine(string.Format("[标注/{0}] {1} | {2}  ({3})", an.Color, an.Quote, an.Note, an.Path));
            }

            return hasAny ? ExitOk : ExitNoMatch;
        }

        private static int RunConvert(string[] args, string dataDir, TextWriter stdout, TextWriter stderr)
        {
            string input = null;
            string output = null;
            bool json = false;

            for (int i = 1; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--json") json = true;
                else if ((a == "-o" || a == "--output") && i + 1 < args.Length) output = args[++i];
                else if (!a.StartsWith("-", StringComparison.Ordinal) && input == null) input = a;
                else { stderr.WriteLine("不支持的参数：" + a); return ExitError; }
            }

            if (string.IsNullOrWhiteSpace(input))
            {
                stderr.WriteLine("用法：MdViewer.Cli convert <input> [-o <out.md>] [--json]");
                return ExitError;
            }

            var settings = SettingsStore.Load(dataDir);
            ImportResult res = DocumentImporter.Convert(input, settings.MarkItDownPath);
            if (!res.Success)
            {
                if (json)
                    stdout.WriteLine(JsonSerializer.Serialize(new { success = false, error = res.Error, engine = res.EngineName }, JsonOpts));
                else
                    stderr.WriteLine(res.Error);
                return ExitError;
            }

            if (!string.IsNullOrWhiteSpace(output))
            {
                string outFull = Path.GetFullPath(output.Trim().Trim('"'));
                AtomicFile.WriteAllText(outFull, res.Markdown, keepBackup: false);
                if (json)
                {
                    stdout.WriteLine(JsonSerializer.Serialize(new
                    {
                        success = true,
                        source = res.SourcePath,
                        output = outFull,
                        engine = res.EngineName,
                        warnings = res.Warnings
                    }, JsonOpts));
                }
                else
                {
                    stdout.WriteLine("已转换并写入：" + outFull);
                }
            }
            else
            {
                if (json)
                {
                    stdout.WriteLine(JsonSerializer.Serialize(new
                    {
                        success = true,
                        source = res.SourcePath,
                        suggestedFileName = res.SuggestedFileName,
                        engine = res.EngineName,
                        warnings = res.Warnings,
                        markdown = res.Markdown
                    }, JsonOpts));
                }
                else
                {
                    stdout.Write(res.Markdown);
                }
            }

            return ExitOk;
        }

        private static int RunExport(string[] args, TextWriter stdout, TextWriter stderr)
        {
            string file = null;
            string format = null;
            string output = null;

            for (int i = 1; i < args.Length; i++)
            {
                string a = args[i];
                if ((a == "--format" || a == "-f") && i + 1 < args.Length) format = args[++i].Trim().ToLowerInvariant();
                else if ((a == "-o" || a == "--output") && i + 1 < args.Length) output = args[++i];
                else if (!a.StartsWith("-", StringComparison.Ordinal) && file == null) file = a;
                else { stderr.WriteLine("不支持的参数：" + a); return ExitError; }
            }

            if (string.IsNullOrWhiteSpace(file) || string.IsNullOrWhiteSpace(format) || string.IsNullOrWhiteSpace(output))
            {
                stderr.WriteLine("用法：MdViewer.Cli export <file> --format html|docx -o <out>");
                return ExitError;
            }

            if (format != "html" && format != "docx")
            {
                stderr.WriteLine("--format 仅支持 html 或 docx");
                return ExitError;
            }

            string inFull = Path.GetFullPath(file.Trim().Trim('"'));
            if (!File.Exists(inFull))
            {
                stderr.WriteLine("源文件不存在：" + inFull);
                return ExitError;
            }

            string outFull = Path.GetFullPath(output.Trim().Trim('"'));
            string md = TextLoader.ReadAllText(inFull);
            RenderedMarkdown rendered = MarkdownRenderer.Render(md);
            rendered.BodyHtml = ImageRewriter.NormalizeRelative(rendered.BodyHtml);

            string title = Path.GetFileNameWithoutExtension(inFull);
            string html = MarkdownRenderer.BuildPage(rendered, new PageOptions
            {
                Title = title,
                ThemeId = MarkdownThemes.DefaultLightId,
                FontSize = 16,
                ContentWidth = 880,
                ForExport = true
            });

            if (format == "html")
            {
                AtomicFile.WriteAllText(outFull, html, keepBackup: false);
            }
            else
            {
                byte[] docx = DocxExport.Build(html, title);
                AtomicFile.WriteAllBytes(outFull, docx, keepBackup: false);
            }

            stdout.WriteLine("已导出 " + format.ToUpperInvariant() + "：" + outFull);
            return ExitOk;
        }

        private static void PrintHelp(TextWriter w)
        {
            w.WriteLine("MdViewer.Cli " + VersionText + " — MdViewer 书库索引、大纲、待办、批注与文档转换命令行工具");
            w.WriteLine();
            w.WriteLine("用法：");
            w.WriteLine("  MdViewer.Cli search <query> [--root <dir>] [--tag <tag>] [--limit 50] [--json]");
            w.WriteLine("  MdViewer.Cli outline <file> [--json]");
            w.WriteLine("  MdViewer.Cli tasks [--root <dir>] [--status open|done|all] [--json]");
            w.WriteLine("  MdViewer.Cli notes [file] [--json]");
            w.WriteLine("  MdViewer.Cli convert <input> [-o <out.md>] [--json]");
            w.WriteLine("  MdViewer.Cli export <file> --format html|docx -o <out>");
            w.WriteLine("  MdViewer.Cli --version | --help");
            w.WriteLine();
            w.WriteLine("退出码：0 = 正常，1 = 参数或运行错误，2 = 无命中结果。");
        }
    }
}
