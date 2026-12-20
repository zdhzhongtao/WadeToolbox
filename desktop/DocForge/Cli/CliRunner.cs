using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Threading;
using DocForge.Core.Config;
using DocForge.Core.Markdown;
using DocForge.Core.Packager;
using DocForge.Core.Pdf;
using DocForge.Core.Pipeline;
using DocForge.Core.Scanning;

namespace DocForge.Cli
{
    public static class CliRunner
    {
        private static readonly HashSet<string> Commands = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "scan", "sanitize", "build", "pack", "pdf", "help", "--help", "-h", "--version", "-v"
        };

        public static int Run(string[] args)
        {
            try
            {
                DocForgePaths.EnsureRuntimeDirectories();
                AuditLog.Init(DocForgePaths.AppDataDir);
            }
            catch { }

            if (args == null || args.Length == 0)
            {
                PrintHelp();
                return 0;
            }

            string cmd = args[0].ToLowerInvariant();
            try
            {
                switch (cmd)
                {
                    case "help":
                    case "--help":
                    case "-h":
                        PrintHelp();
                        return 0;

                    case "--version":
                    case "-v":
                        Console.WriteLine(typeof(CliRunner).Assembly.GetName().Version?.ToString(3) ?? "0.1.0");
                        return 0;

                    case "scan":
                        return RunScan(args.Skip(1).ToArray());

                    case "sanitize":
                        return RunSanitize(args.Skip(1).ToArray());

                    case "build":
                        return RunBuild(args.Skip(1).ToArray());

                    case "pack":
                        return RunPack(args.Skip(1).ToArray());

                    case "pdf":
                        return RunPdf(args.Skip(1).ToArray());

                    default:
                        Console.Error.WriteLine($"未知子命令：{args[0]}");
                        PrintHelp();
                        return 1;
                }
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("执行失败：" + ex.Message);
                AuditLog.Error("CLI 执行异常: " + cmd, ex);
                return 1;
            }
        }

        private static int RunScan(string[] args)
        {
            var opts = ParseArgs(args);
            if (opts.ShowHelp)
            {
                PrintHelp();
                return 0;
            }
            if (string.IsNullOrWhiteSpace(opts.InputPath))
            {
                Console.Error.WriteLine("错误：请指定待扫描的文件或目录。用法：docforge scan <path> [选项]");
                return 1;
            }

            var scanOpts = BuildScanOptions(opts);
            var pipeline = new DeliveryPipeline();
            var result = pipeline.Scan(opts.InputPath, scanOpts);

            if (opts.JsonOutput)
            {
                var report = new CliScanReport
                {
                    SourcePath = result.SourcePath,
                    ActiveCustomerProfile = result.ActiveCustomerProfile,
                    ScannedFileCount = result.ScannedFileCount,
                    BlockCount = result.BlockCount,
                    WarningCount = result.WarningCount,
                    IgnoredCount = result.IgnoredCount,
                    SkippedBinaryCount = result.SkippedBinaryCount,
                    SkippedFiles = result.SkippedFiles,
                    ImageCount = result.ImageCount,
                    ImageReminder = result.ImageReminder,
                    DurationMs = result.DurationMs,
                    Findings = result.Findings
                };
                Console.WriteLine(JsonSerializer.Serialize(report, DocForgeJsonContext.Default.CliScanReport));
            }
            else
            {
                Console.WriteLine($"[DocForge scan] 源路径：{result.SourcePath}");
                Console.WriteLine($"  扫描文件：{result.ScannedFileCount}，阻断：{result.BlockCount}，警告：{result.WarningCount}，已忽略：{result.IgnoredCount}，耗时：{result.DurationMs} ms");
                if (result.ImageCount > 0)
                    Console.WriteLine($"  [提示] {result.ImageReminder}");
                if (result.SkippedFiles.Count > 0)
                    Console.WriteLine($"  [提示] 有 {result.SkippedFiles.Count} 个非文本/二进制文件未扫描（如 .pdf/.zip/.bin）：{string.Join("、", result.SkippedFiles.Take(5))}{(result.SkippedFiles.Count > 5 ? " 等" : "")}");

                foreach (var f in result.Findings.Where(x => !x.IsIgnored))
                {
                    Console.WriteLine($"  [{f.SeverityLabel}] {f.RuleId} | {f.RelativePath}:{f.Line}:{f.Column} | {f.RuleName} | {f.MaskedPreview}");
                }

                if (!result.HasBlockingFindings && result.WarningCount == 0)
                    Console.WriteLine("  未发现敏感信息命中。");
            }

            return result.HasBlockingFindings ? 2 : 0;
        }

        private static int RunSanitize(string[] args)
        {
            var opts = ParseArgs(args);
            if (opts.ShowHelp)
            {
                PrintHelp();
                return 0;
            }
            if (string.IsNullOrWhiteSpace(opts.InputPath) || string.IsNullOrWhiteSpace(opts.OutputDir))
            {
                Console.Error.WriteLine("错误：用法 docforge sanitize <path> -o <outputDir> [选项]");
                return 1;
            }

            var scanOpts = BuildScanOptions(opts);
            string mapsDir = string.IsNullOrWhiteSpace(opts.MapsDir) ? DocForgePaths.MapsDir : opts.MapsDir;
            var pipeline = new DeliveryPipeline();
            var result = pipeline.Sanitize(
                opts.InputPath,
                opts.OutputDir,
                scanOpts,
                mapsDir,
                encryptMapsWithDpapi: !opts.NoEncryptMap,
                mapRetentionDays: 7);

            if (opts.JsonOutput)
            {
                var report = new CliSanitizeReport
                {
                    SessionId = result.SessionId,
                    SourcePath = result.SourcePath,
                    OutputDir = result.OutputDir,
                    MapFilePath = result.MapFilePath,
                    TotalFiles = result.TotalFiles,
                    ModifiedFiles = result.ModifiedFiles,
                    TotalReplacements = result.TotalReplacements,
                    UniqueEntitiesMapped = result.UniqueEntitiesMapped,
                    UnresolvedManualReviewBlocks = result.UnresolvedManualReviewBlocks,
                    ImageCount = result.ImageFiles.Count,
                    ImageReminder = result.ImageReminder,
                    UncopiedCount = result.UncopiedFiles.Count,
                    UncopiedFiles = result.UncopiedFiles,
                    UncopiedReminder = result.UncopiedReminder,
                    UnsanitizedOoxmlCount = result.UnsanitizedOoxmlFiles.Count,
                    UnsanitizedOoxmlFiles = result.UnsanitizedOoxmlFiles,
                    UnsanitizedOoxmlReminder = result.UnsanitizedOoxmlReminder,
                    UnsanitizedTruncatedCount = result.UnsanitizedTruncatedFiles.Count,
                    UnsanitizedTruncatedFiles = result.UnsanitizedTruncatedFiles,
                    UnsanitizedTruncatedReminder = result.UnsanitizedTruncatedReminder
                };
                Console.WriteLine(JsonSerializer.Serialize(report, DocForgeJsonContext.Default.CliSanitizeReport));
            }
            else
            {
                Console.WriteLine($"[DocForge sanitize] 会话：{result.SessionId}");
                Console.WriteLine($"  源路径（只读）：{result.SourcePath}");
                Console.WriteLine($"  脱敏输出目录：{result.OutputDir}");
                Console.WriteLine($"  处理文件：{result.TotalFiles}（修改 {result.ModifiedFiles}），替换次数：{result.TotalReplacements}，一致映射实体数：{result.UniqueEntitiesMapped}");
                if (!string.IsNullOrEmpty(result.MapFilePath))
                    Console.WriteLine($"  本地映射表（严禁外发）：{result.MapFilePath}");
                if (result.UnresolvedManualReviewBlocks > 0)
                    Console.WriteLine($"  [阻断] 尚有 {result.UnresolvedManualReviewBlocks} 项 S-05 跨客户/禁用词命中或未自动脱敏项需人工核对。");
                if (result.ImageFiles.Count > 0)
                    Console.WriteLine($"  [提示] {result.ImageReminder}");
                if (result.UncopiedFiles.Count > 0)
                    Console.WriteLine($"  [警告] {result.UncopiedReminder}");
                if (result.UnsanitizedOoxmlFiles.Count > 0)
                    Console.WriteLine($"  [警告] {result.UnsanitizedOoxmlReminder}");
                if (result.UnsanitizedTruncatedFiles.Count > 0)
                    Console.WriteLine($"  [警告] {result.UnsanitizedTruncatedReminder}");
            }

            return result.UnresolvedManualReviewBlocks > 0 ? 2 : 0;
        }

        private static int RunBuild(string[] args)
        {
            var opts = ParseArgs(args);
            if (opts.ShowHelp)
            {
                PrintHelp();
                return 0;
            }
            if (string.IsNullOrWhiteSpace(opts.InputPath) || string.IsNullOrWhiteSpace(opts.OutputDir))
            {
                Console.Error.WriteLine("错误：用法 docforge build <input.md> -o <outputDir> [选项]");
                return 1;
            }

            var builtIn = EmbeddedAssets.LoadBuiltInDefaultTemplate();
            var template = TemplateStore.Resolve(opts.TemplateIdOrPath, DocForgePaths.UserTemplatesDir, builtIn);
            var scanOpts = BuildScanOptions(opts);
            string mapsDir = string.IsNullOrWhiteSpace(opts.MapsDir) ? DocForgePaths.MapsDir : opts.MapsDir;

            var buildResult = RunWithStaDispatcher(async () =>
            {
                IMermaidRenderer renderer = null;
                WebView2MermaidRenderer wvRenderer = null;
                try
                {
                    if (!opts.NoMermaid)
                    {
                        wvRenderer = new WebView2MermaidRenderer(DocForgePaths.CacheDir);
                        renderer = wvRenderer;
                    }
                    else
                    {
                        renderer = new NullMermaidRenderer("CLI 参数 --no-mermaid 已禁用离屏渲染");
                    }

                    var pipeline = new DeliveryPipeline();
                    return await pipeline.BuildAsync(new BuildRequest
                    {
                        InputMarkdownPath = opts.InputPath,
                        OutputDir = opts.OutputDir,
                        Template = template,
                        ScanOptions = scanOpts,
                        SanitizeBeforeExport = opts.SanitizeFirst,
                        AllowBlockedWithExemption = opts.AllowBlocked,
                        ExemptionReason = opts.ExemptReason,
                        ExportHtml = opts.ExportHtml,
                        IncludeCover = !opts.NoCover,
                        IncludeToc = !opts.NoToc,
                        RenderMermaid = !opts.NoMermaid,
                        MermaidRenderer = renderer,
                        MapsDir = mapsDir,
                        EncryptMapsWithDpapi = !opts.NoEncryptMap,
                        MapRetentionDays = 7
                    }, CancellationToken.None);
                }
                finally
                {
                    wvRenderer?.Dispose();
                }
            });

            string outputPdfPath = string.Empty;
            string pdfMethod = string.Empty;
            string pdfWarning = string.Empty;
            if (opts.ExportPdf && !buildResult.BlockedByGate && buildResult.Success)
            {
                if (string.IsNullOrWhiteSpace(buildResult.OutputDocxPath))
                {
                    pdfWarning = "构建未产出 .docx，无法同步导出 PDF。";
                }
                else
                {
                    string pdfPath = Path.ChangeExtension(buildResult.OutputDocxPath, ".pdf");
                    var pdfResult = PdfExporter.Export(buildResult.OutputDocxPath, pdfPath, new PdfExportOptions
                    {
                        Method = PdfExportMethod.Auto,
                        CompanionHtmlPath = buildResult.OutputHtmlPath ?? string.Empty
                    });
                    if (pdfResult.Success)
                    {
                        outputPdfPath = pdfResult.OutputPath;
                        pdfMethod = pdfResult.MethodLabel;
                    }
                    else
                    {
                        pdfWarning = pdfResult.Message;
                    }
                }
                if (!string.IsNullOrEmpty(pdfWarning))
                    buildResult.Warnings.Add("[PDF] " + pdfWarning);
            }

            if (opts.JsonOutput)
            {
                var report = new CliBuildReport
                {
                    Success = buildResult.Success,
                    BlockedByGate = buildResult.BlockedByGate,
                    Message = buildResult.Message,
                    OutputDocxPath = buildResult.OutputDocxPath,
                    OutputHtmlPath = buildResult.OutputHtmlPath,
                    MapFilePath = buildResult.MapFilePath,
                    TemplateId = buildResult.TemplateId,
                    SanitizedInPipeline = buildResult.SanitizedInPipeline,
                    BlockCount = buildResult.ScanResult.BlockCount,
                    WarningCount = buildResult.ScanResult.WarningCount,
                    ImageCount = buildResult.ScanResult.ImageCount,
                    EmbeddedImageCount = buildResult.EmbeddedImageCount,
                    MermaidTotalCount = buildResult.MermaidTotalCount,
                    MermaidRenderedCount = buildResult.MermaidRenderedCount,
                    MermaidFallbackCount = buildResult.MermaidFallbackCount,
                    Warnings = buildResult.Warnings,
                    OutputPdfPath = outputPdfPath,
                    PdfMethod = pdfMethod,
                    PdfWarning = pdfWarning
                };
                Console.WriteLine(JsonSerializer.Serialize(report, DocForgeJsonContext.Default.CliBuildReport));
            }
            else
            {
                if (buildResult.BlockedByGate)
                {
                    Console.Error.WriteLine($"[拦截] {buildResult.Message}");
                    foreach (var f in buildResult.ScanResult.Findings.Where(x => !x.IsIgnored && x.Severity == ScanSeverity.Block))
                        Console.Error.WriteLine($"  [阻断] {f.RuleId} | {f.RelativePath}:{f.Line}:{f.Column} | {f.MaskedPreview}");
                }
                else
                {
                    Console.WriteLine($"[DocForge build] {buildResult.Message}");
                    Console.WriteLine($"  模板：{buildResult.TemplateId}");
                    Console.WriteLine($"  Word 成品：{buildResult.OutputDocxPath}");
                    if (!string.IsNullOrEmpty(buildResult.OutputHtmlPath))
                        Console.WriteLine($"  HTML 副本：{buildResult.OutputHtmlPath}");
                    if (!string.IsNullOrEmpty(outputPdfPath))
                        Console.WriteLine($"  PDF 副本：{outputPdfPath}（{pdfMethod}）");
                    if (!string.IsNullOrEmpty(buildResult.MapFilePath))
                        Console.WriteLine($"  本地映射表（严禁外发）：{buildResult.MapFilePath}");
                    if (buildResult.MermaidTotalCount > 0)
                        Console.WriteLine($"  Mermaid 图表：成功渲染 {buildResult.MermaidRenderedCount} / 共 {buildResult.MermaidTotalCount}（降级 {buildResult.MermaidFallbackCount}）");
                    foreach (var w in buildResult.Warnings)
                        Console.WriteLine($"  [提示] {w}");
                }
            }

            if (buildResult.BlockedByGate) return 2;
            return buildResult.Success ? 0 : 1;
        }

        private static int RunPack(string[] args)
        {
            var opts = ParsePackArgs(args);
            if (opts.ShowHelp)
            {
                PrintPackHelp();
                return 0;
            }
            if (string.IsNullOrWhiteSpace(opts.CurrentDir))
            {
                Console.Error.WriteLine("错误：请指定当前发布目录。用法：docforge pack --current <dir> [--baseline <dir>] [-o <zip>] [--name <名称>] [--scan] [--json]");
                return 1;
            }

            string currentFull = Path.GetFullPath(opts.CurrentDir);
            if (!Directory.Exists(currentFull))
            {
                Console.Error.WriteLine("错误：当前发布目录不存在：" + currentFull);
                return 1;
            }

            if (opts.Scan)
            {
                var scanCliArgs = new CliArgs
                {
                    CustomerProfile = opts.CustomerProfile,
                    RulesFile = opts.RulesFile,
                    EscalatePii = opts.EscalatePii
                };
                foreach (string deny in opts.DenyTerms) scanCliArgs.DenyTerms.Add(deny);
                ScanResult scanResult = new DeliveryPipeline().Scan(currentFull, BuildScanOptions(scanCliArgs));

                if (scanResult.HasBlockingFindings)
                {
                    if (opts.JsonOutput)
                    {
                        Console.WriteLine(JsonSerializer.Serialize(BuildCliScanReport(scanResult), DocForgeJsonContext.Default.CliScanReport));
                    }
                    else
                    {
                        Console.Error.WriteLine($"[拦截] 打包前扫描发现 {scanResult.BlockCount} 项阻断级敏感信息，已中止打包。请先修复或脱敏后重试：");
                        foreach (var f in scanResult.Findings.Where(x => !x.IsIgnored && x.Severity == ScanSeverity.Block))
                            Console.Error.WriteLine($"  [阻断] {f.RuleId} | {f.RelativePath}:{f.Line}:{f.Column} | {f.MaskedPreview}");
                    }
                    return 2;
                }

                if (scanResult.WarningCount > 0 && !opts.JsonOutput)
                    Console.Error.WriteLine($"[提示] 打包前扫描发现 {scanResult.WarningCount} 项警告（不阻断打包），建议运行 docforge scan 查看明细。");
            }

            PackResult result = PackagerService.Pack(new PackRequest
            {
                CurrentDir = currentFull,
                BaselineDir = opts.BaselineDir,
                OutputZipPath = opts.OutputZip,
                ReleaseName = opts.ReleaseName
            });

            if (opts.JsonOutput)
            {
                var report = new CliPackReport
                {
                    OutputZipPath = result.OutputZipPath,
                    ReleaseName = result.ReleaseName,
                    GeneratedAtUtc = result.Manifest.GeneratedAtUtc,
                    AddedCount = result.AddedCount,
                    ModifiedCount = result.ModifiedCount,
                    DeletedCount = result.DeletedCount,
                    UnchangedCount = result.UnchangedCount,
                    TotalChangedCount = result.Manifest.Items.Count,
                    DurationMs = result.DurationMs,
                    Items = result.Manifest.Items,
                    Warnings = result.Warnings
                };
                Console.WriteLine(JsonSerializer.Serialize(report, DocForgeJsonContext.Default.CliPackReport));
            }
            else
            {
                Console.WriteLine($"[DocForge pack] 发布包已生成：{result.OutputZipPath}");
                Console.WriteLine($"  发布名称：{result.ReleaseName} · 生成时间（UTC）：{result.Manifest.GeneratedAtUtc}");
                Console.WriteLine($"  基线对比：新增 {result.AddedCount} / 修改 {result.ModifiedCount} / 删除 {result.DeletedCount} / 未变化 {result.UnchangedCount}（耗时 {result.DurationMs} ms）");
                Console.WriteLine("  包内文件：files/（发布本体）、SHA256SUMS.txt（校验清单）、manifest.json（机器可读变更清单）、DEPLOY-CHECKLIST.md（部署/回滚签收单）");
                foreach (var w in result.Warnings)
                    Console.WriteLine($"  [提示] {w}");
            }
            return 0;
        }

        private static int RunPdf(string[] args)
        {
            var opts = ParsePdfArgs(args);
            if (opts.ShowHelp)
            {
                PrintPdfHelp();
                return 0;
            }
            if (string.IsNullOrWhiteSpace(opts.InputPath) || string.IsNullOrWhiteSpace(opts.OutputPath))
            {
                Console.Error.WriteLine("错误：用法 docforge pdf <input.docx|input.html> -o <output.pdf> [--html <配套.html>] [--method auto|word|edge] [--edge <msedge.exe>] [--json]");
                return 1;
            }

            PdfExportMethod method;
            switch ((opts.MethodText ?? "auto").Trim().ToLowerInvariant())
            {
                case "auto": method = PdfExportMethod.Auto; break;
                case "word":
                case "wordcom": method = PdfExportMethod.WordCom; break;
                case "edge": method = PdfExportMethod.EdgeHeadless; break;
                default:
                    Console.Error.WriteLine("错误：--method 仅支持 auto / word / edge，当前值：" + opts.MethodText);
                    return 1;
            }

            PdfExportResult result = PdfExporter.Export(opts.InputPath, opts.OutputPath, new PdfExportOptions
            {
                Method = method,
                CompanionHtmlPath = opts.HtmlPath,
                EdgeExecutablePath = opts.EdgePath,
                TimeoutSeconds = opts.TimeoutSeconds > 0 ? opts.TimeoutSeconds : 90
            });

            if (opts.JsonOutput)
            {
                var report = new CliPdfReport
                {
                    Success = result.Success,
                    OutputPath = result.OutputPath,
                    Method = result.Method,
                    MethodLabel = result.MethodLabel,
                    Message = result.Message,
                    Warnings = result.Warnings
                };
                Console.WriteLine(JsonSerializer.Serialize(report, DocForgeJsonContext.Default.CliPdfReport));
            }
            else if (result.Success)
            {
                Console.WriteLine($"[DocForge pdf] {result.Message}");
                Console.WriteLine($"  输出 PDF：{result.OutputPath}");
                Console.WriteLine($"  导出方式：{result.MethodLabel}");
                foreach (var w in result.Warnings)
                    Console.WriteLine($"  [提示] {w}");
            }
            else
            {
                Console.Error.WriteLine(result.Message);
                foreach (var w in result.Warnings)
                    Console.Error.WriteLine($"  [提示] {w}");
            }

            return result.Success ? 0 : 1;
        }

        private static CliScanReport BuildCliScanReport(ScanResult result)
        {
            return new CliScanReport
            {
                SourcePath = result.SourcePath,
                ActiveCustomerProfile = result.ActiveCustomerProfile,
                ScannedFileCount = result.ScannedFileCount,
                BlockCount = result.BlockCount,
                WarningCount = result.WarningCount,
                IgnoredCount = result.IgnoredCount,
                SkippedBinaryCount = result.SkippedBinaryCount,
                ImageCount = result.ImageCount,
                ImageReminder = result.ImageReminder,
                DurationMs = result.DurationMs,
                Findings = result.Findings
            };
        }

        private static PackArgs ParsePackArgs(string[] args)
        {
            var parsed = new PackArgs();
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                switch (a)
                {
                    case "-h":
                    case "--help":
                        parsed.ShowHelp = true;
                        break;
                    case "--current":
                        parsed.CurrentDir = NextValue(args, ref i, a);
                        break;
                    case "--baseline":
                        parsed.BaselineDir = NextValue(args, ref i, a);
                        break;
                    case "-o":
                    case "--output":
                        parsed.OutputZip = NextValue(args, ref i, a);
                        break;
                    case "--name":
                        parsed.ReleaseName = NextValue(args, ref i, a);
                        break;
                    case "--scan":
                        parsed.Scan = true;
                        break;
                    case "--json":
                        parsed.JsonOutput = true;
                        break;
                    case "-c":
                    case "--customer":
                        parsed.CustomerProfile = NextValue(args, ref i, a);
                        break;
                    case "--rules":
                        parsed.RulesFile = NextValue(args, ref i, a);
                        break;
                    case "--deny":
                    {
                        string val = NextValue(args, ref i, a);
                        foreach (var piece in val.Split(new[] { ',', ';', '，' }, StringSplitOptions.RemoveEmptyEntries))
                            parsed.DenyTerms.Add(piece.Trim());
                        break;
                    }
                    case "--escalate-pii":
                        parsed.EscalatePii = true;
                        break;
                    default:
                        if (a.StartsWith("-", StringComparison.Ordinal))
                            throw new ArgumentException($"未知选项：{a}");
                        if (string.IsNullOrEmpty(parsed.CurrentDir))
                            parsed.CurrentDir = a;
                        else
                            throw new ArgumentException($"多余的位置参数：{a}");
                        break;
                }
            }
            return parsed;
        }

        private sealed class PackArgs
        {
            public bool ShowHelp { get; set; }
            public bool Scan { get; set; }
            public bool JsonOutput { get; set; }
            public string CurrentDir { get; set; } = string.Empty;
            public string BaselineDir { get; set; } = string.Empty;
            public string OutputZip { get; set; } = string.Empty;
            public string ReleaseName { get; set; } = string.Empty;
            public string CustomerProfile { get; set; } = string.Empty;
            public string RulesFile { get; set; } = string.Empty;
            public List<string> DenyTerms { get; } = new List<string>();
            public bool EscalatePii { get; set; }
        }

        private static PdfArgs ParsePdfArgs(string[] args)
        {
            var parsed = new PdfArgs();
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                switch (a)
                {
                    case "-h":
                    case "--help":
                        parsed.ShowHelp = true;
                        break;
                    case "-o":
                    case "--output":
                        parsed.OutputPath = NextValue(args, ref i, a);
                        break;
                    case "--html":
                        parsed.HtmlPath = NextValue(args, ref i, a);
                        break;
                    case "--method":
                        parsed.MethodText = NextValue(args, ref i, a);
                        break;
                    case "--edge":
                        parsed.EdgePath = NextValue(args, ref i, a);
                        break;
                    case "--timeout":
                    {
                        string val = NextValue(args, ref i, a);
                        if (!int.TryParse(val, out int sec) || sec <= 0)
                            throw new ArgumentException("--timeout 必须为正整数（秒）：" + val);
                        parsed.TimeoutSeconds = sec;
                        break;
                    }
                    case "--json":
                        parsed.JsonOutput = true;
                        break;
                    default:
                        if (a.StartsWith("-", StringComparison.Ordinal))
                            throw new ArgumentException($"未知选项：{a}");
                        if (string.IsNullOrEmpty(parsed.InputPath))
                            parsed.InputPath = a;
                        else
                            throw new ArgumentException($"多余的位置参数：{a}");
                        break;
                }
            }
            return parsed;
        }

        private sealed class PdfArgs
        {
            public bool ShowHelp { get; set; }
            public bool JsonOutput { get; set; }
            public string InputPath { get; set; } = string.Empty;
            public string OutputPath { get; set; } = string.Empty;
            public string HtmlPath { get; set; } = string.Empty;
            public string MethodText { get; set; } = "auto";
            public string EdgePath { get; set; } = string.Empty;
            public int TimeoutSeconds { get; set; } = 90;
        }

        private static void PrintPackHelp()
        {
            Console.WriteLine("DocForge.Cli pack · 发布包基线对比、SHA-256 校验清单、部署/回滚签收单与 zip 打包（F-07）");
            Console.WriteLine();
            Console.WriteLine("用法：");
            Console.WriteLine("  DocForge.Cli.exe pack --current <当前发布目录> [--baseline <上一版基线目录>] [-o <输出.zip>] [--name <发布名称>] [--scan] [--json]");
            Console.WriteLine();
            Console.WriteLine("选项：");
            Console.WriteLine("  --current <dir>       当前待交付的发布目录（必填，也可作为唯一位置参数传入）");
            Console.WriteLine("  --baseline <dir>      上一版基线目录（缺省时全部文件记为新增）");
            Console.WriteLine("  -o, --output <zip>    输出 zip 路径（缺省输出到发布目录上级：Release-<名称>-<时间>.zip）");
            Console.WriteLine("  --name <名称>         发布名称（默认取发布目录名；写入 manifest 与签收单）");
            Console.WriteLine("  --scan                打包前执行 S-01~S-05 扫描（含 .docx/.xlsx/.pptx 反向扫敏）；存在阻断项返回 2 且不打包");
            Console.WriteLine("  -c, --customer <id>   配合 --scan：目标客户 ID（启用 S-05 跨客户防串名阻断）");
            Console.WriteLine("  --rules <file>        配合 --scan：指定自定义 rules-custom.json 路径");
            Console.WriteLine("  --deny <t1,t2>        配合 --scan：临时追加禁用词");
            Console.WriteLine("  --escalate-pii        配合 --scan：S-03 个人标识升为阻断级");
            Console.WriteLine("  --json                输出结构化 JSON（打包结果或阻断时的扫描报告）");
            Console.WriteLine("  -h, --help            显示本帮助");
            Console.WriteLine();
            Console.WriteLine("zip 结构：files/（发布本体）+ SHA256SUMS.txt + manifest.json + DEPLOY-CHECKLIST.md");
        }

        private static void PrintPdfHelp()
        {
            Console.WriteLine("DocForge.Cli pdf · 导出不可编辑 PDF 副本（F-09）");
            Console.WriteLine();
            Console.WriteLine("用法：");
            Console.WriteLine("  DocForge.Cli.exe pdf <input.docx|input.html> -o <output.pdf> [选项]");
            Console.WriteLine();
            Console.WriteLine("选项：");
            Console.WriteLine("  -o, --output <pdf>    输出 PDF 路径（必须以 .pdf 结尾；成功前写临时文件，不破坏已有 PDF）");
            Console.WriteLine("  --html <file>         输入为 .docx 且本机无 Word 时，用该配套 HTML 交给 Edge 无头打印兜底");
            Console.WriteLine("  --method <mode>       auto（默认：.docx 先 Word COM、失败再 Edge；.html 走 Edge）/ word / edge");
            Console.WriteLine("  --edge <msedge.exe>   显式指定 Microsoft Edge 可执行文件路径");
            Console.WriteLine("  --timeout <秒>        Edge 无头打印超时（默认 90 秒）");
            Console.WriteLine("  --json                输出结构化 JSON 结果");
            Console.WriteLine("  -h, --help            显示本帮助");
        }

        private static T RunWithStaDispatcher<T>(Func<Task<T>> action)
        {
            var dispatcher = Dispatcher.CurrentDispatcher;
            var previousContext = SynchronizationContext.Current;
            SynchronizationContext.SetSynchronizationContext(new DispatcherSynchronizationContext(dispatcher));
            var frame = new DispatcherFrame();
            T result = default;
            Exception error = null;

            _ = Execute();

            async Task Execute()
            {
                try
                {
                    result = await action();
                }
                catch (Exception ex)
                {
                    error = ex;
                }
                finally
                {
                    frame.Continue = false;
                }
            }

            try
            {
                Dispatcher.PushFrame(frame);
            }
            finally
            {
                SynchronizationContext.SetSynchronizationContext(previousContext);
            }
            if (error != null) throw error;
            return result;
        }

        private static ScanOptions BuildScanOptions(CliArgs opts)
        {
            CustomRulesConfig customRules = string.IsNullOrWhiteSpace(opts.RulesFile)
                ? ProfileStore.Load(DocForgePaths.AppDataDir)
                : ProfileStore.LoadFile(opts.RulesFile);

            return new ScanOptions
            {
                TargetCustomerProfile = opts.CustomerProfile,
                CustomRules = customRules,
                ExtraDenyTerms = opts.DenyTerms,
                EscalatePiiToBlock = opts.EscalatePii
            };
        }

        private static CliArgs ParseArgs(string[] args)
        {
            var parsed = new CliArgs();
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                switch (a)
                {
                    case "-h":
                    case "--help":
                        parsed.ShowHelp = true;
                        break;
                    case "-o":
                    case "--output":
                        parsed.OutputDir = NextValue(args, ref i, a);
                        break;
                    case "-t":
                    case "--template":
                        parsed.TemplateIdOrPath = NextValue(args, ref i, a);
                        break;
                    case "-c":
                    case "--customer":
                        parsed.CustomerProfile = NextValue(args, ref i, a);
                        break;
                    case "--deny":
                    {
                        string val = NextValue(args, ref i, a);
                        foreach (var piece in val.Split(new[] { ',', ';', '，' }, StringSplitOptions.RemoveEmptyEntries))
                            parsed.DenyTerms.Add(piece.Trim());
                        break;
                    }
                    case "--rules":
                        parsed.RulesFile = NextValue(args, ref i, a);
                        break;
                    case "--maps-dir":
                        parsed.MapsDir = NextValue(args, ref i, a);
                        break;
                    case "--exempt-reason":
                        parsed.ExemptReason = NextValue(args, ref i, a);
                        break;
                    case "--escalate-pii":
                        parsed.EscalatePii = true;
                        break;
                    case "--sanitize":
                        parsed.SanitizeFirst = true;
                        break;
                    case "--allow-blocked":
                        parsed.AllowBlocked = true;
                        break;
                    case "--html":
                        parsed.ExportHtml = true;
                        break;
                    case "--pdf":
                        parsed.ExportPdf = true;
                        break;
                    case "--no-cover":
                        parsed.NoCover = true;
                        break;
                    case "--no-toc":
                        parsed.NoToc = true;
                        break;
                    case "--no-mermaid":
                        parsed.NoMermaid = true;
                        break;
                    case "--no-encrypt-map":
                        parsed.NoEncryptMap = true;
                        break;
                    case "--json":
                        parsed.JsonOutput = true;
                        break;
                    default:
                        if (a.StartsWith("-", StringComparison.Ordinal))
                            throw new ArgumentException($"未知选项：{a}");
                        if (string.IsNullOrEmpty(parsed.InputPath))
                            parsed.InputPath = a;
                        else
                            throw new ArgumentException($"多余的位置参数：{a}");
                        break;
                }
            }
            return parsed;
        }

        private static string NextValue(string[] args, ref int index, string flag)
        {
            if (index + 1 >= args.Length)
                throw new ArgumentException($"参数 {flag} 缺少取值。");
            return args[++index];
        }

        private static void PrintHelp()
        {
            Console.WriteLine("DocForge.Cli · 技术交付文档工厂与脱敏网关（命令行入口，图形界面见 DocForge.exe）");
            Console.WriteLine();
            Console.WriteLine("用法：");
            Console.WriteLine("  DocForge.exe                                        启动图形界面（WPF，无命令行输出）");
            Console.WriteLine("  DocForge.Cli.exe scan <文件或目录> [选项]           执行 S-01~S-05 敏感扫描（含 .docx/.xlsx/.pptx 反向扫敏；阻断返回 2）");
            Console.WriteLine("  DocForge.Cli.exe sanitize <文件或目录> -o <输出目录>  生成一致性脱敏副本（映射表仅存本地应用数据）");
            Console.WriteLine("  DocForge.Cli.exe build <input.md> -o <输出目录> [选项] 经扫敏门禁后导出品牌 .docx / 无脚本 HTML / 可选 PDF");
            Console.WriteLine("  DocForge.Cli.exe pack --current <dir> [--baseline <dir>] [-o <zip>] [--scan]  发布包基线对比 + SHA-256 清单 + 签收单 zip");
            Console.WriteLine("  DocForge.Cli.exe pdf <input.docx|.html> -o <out.pdf> 导出不可编辑 PDF 副本（Word COM / Edge 无头，详见 pdf --help）");
            Console.WriteLine();
            Console.WriteLine("常用选项：");
            Console.WriteLine("  -o, --output <dir>         独立输出目录（严禁等于源目录或在源目录内）");
            Console.WriteLine("  -t, --template <id|.dotx>  模板 ID 或本地 .dotx 路径（默认 builtin default）");
            Console.WriteLine("  -c, --customer <id>        当前交付目标客户 ID（启用 S-05 跨客户防串名阻断）");
            Console.WriteLine("  --deny <t1,t2>             临时追加 S-05 禁用词（逗号分隔）");
            Console.WriteLine("  --rules <file>             指定自定义 rules-custom.json 路径");
            Console.WriteLine("  --escalate-pii             将 S-03 个人标识（邮箱/手机/身份证）升为阻断级");
            Console.WriteLine("  --sanitize                 build 前自动先执行一致性脱敏（仍拦截 S-05 残留）");
            Console.WriteLine("  --allow-blocked            搭配 --exempt-reason 填写豁免原因后放行");
            Console.WriteLine("  --exempt-reason <text>     豁免原因（写入审计日志）");
            Console.WriteLine("  --html                     build 时同步输出无脚本离线 HTML");
            Console.WriteLine("  --pdf                      build 时同步导出不可编辑 PDF 副本（本机 Word COM；无 Word 时配合 --html 走 Edge 无头打印）");
            Console.WriteLine("  --no-cover / --no-toc      跳过自动封面 / 目录");
            Console.WriteLine("  --no-mermaid               跳过 WebView2 离屏 Mermaid 渲染（保留源码块）");
            Console.WriteLine("  --no-encrypt-map           映射表以明文 JSON 保存（默认 DPAPI 加密）");
            Console.WriteLine("  --json                     输出结构化 JSON（便于脚本接入）");
            Console.WriteLine("  -h, --help / -v, --version 帮助与版本");
        }

        private sealed class CliArgs
        {
            public bool ShowHelp { get; set; }
            public string InputPath { get; set; } = string.Empty;
            public string OutputDir { get; set; } = string.Empty;
            public string TemplateIdOrPath { get; set; } = string.Empty;
            public string CustomerProfile { get; set; } = string.Empty;
            public List<string> DenyTerms { get; } = new List<string>();
            public string RulesFile { get; set; } = string.Empty;
            public string MapsDir { get; set; } = string.Empty;
            public string ExemptReason { get; set; } = string.Empty;
            public bool EscalatePii { get; set; }
            public bool SanitizeFirst { get; set; }
            public bool AllowBlocked { get; set; }
            public bool ExportHtml { get; set; }
            public bool ExportPdf { get; set; }
            public bool NoCover { get; set; }
            public bool NoToc { get; set; }
            public bool NoMermaid { get; set; }
            public bool NoEncryptMap { get; set; }
            public bool JsonOutput { get; set; }
        }
    }
}
