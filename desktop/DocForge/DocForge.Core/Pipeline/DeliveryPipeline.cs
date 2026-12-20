using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using DocForge.Core.Config;
using DocForge.Core.Docx;
using DocForge.Core.Html;
using DocForge.Core.Markdown;
using DocForge.Core.Sanitizer;
using DocForge.Core.Scanning;

namespace DocForge.Core.Pipeline
{
    public sealed class BuildRequest
    {
        public string InputMarkdownPath { get; set; } = string.Empty;
        public string OutputDir { get; set; } = string.Empty;
        public TemplateEntry Template { get; set; }
        public ScanOptions ScanOptions { get; set; } = new ScanOptions();
        public bool SanitizeBeforeExport { get; set; }
        public bool AllowBlockedWithExemption { get; set; }
        public string ExemptionReason { get; set; } = string.Empty;
        public bool ExportHtml { get; set; }
        public bool IncludeCover { get; set; } = true;
        public bool IncludeToc { get; set; } = true;
        public bool RenderMermaid { get; set; } = true;
        public IMermaidRenderer MermaidRenderer { get; set; }
        public string MapsDir { get; set; } = string.Empty;
        public bool EncryptMapsWithDpapi { get; set; } = true;
        public int MapRetentionDays { get; set; } = 7;
    }

    public sealed class BuildResult
    {
        public bool Success { get; set; }
        public bool BlockedByGate { get; set; }
        public string Message { get; set; } = string.Empty;
        public string OutputDocxPath { get; set; } = string.Empty;
        public string OutputHtmlPath { get; set; } = string.Empty;
        public string MapFilePath { get; set; } = string.Empty;
        public string TemplateId { get; set; } = string.Empty;
        public string ExemptionReason { get; set; } = string.Empty;
        public bool SanitizedInPipeline { get; set; }
        public int EmbeddedImageCount { get; set; }
        public int MermaidTotalCount { get; set; }
        public int MermaidRenderedCount { get; set; }
        public int MermaidFallbackCount { get; set; }
        public ScanResult ScanResult { get; set; } = new ScanResult();
        public List<string> Warnings { get; set; } = new List<string>();
    }

    /// <summary>
    /// 统一交付流水线：扫敏 → 门禁拦截 → 可选一致脱敏 → 品牌 .docx 与无脚本 HTML 导出 → 审计记录。
    /// </summary>
    public sealed class DeliveryPipeline
    {
        public ScanResult Scan(string sourcePath, ScanOptions options = null)
        {
            var engine = new RuleEngine(options);
            var scan = engine.ScanPath(sourcePath);

            AuditLog.RecordAction(
                "SCAN",
                $"files={scan.ScannedFileCount}, blocks={scan.BlockCount}, warnings={scan.WarningCount}, ignored={scan.IgnoredCount}, images={scan.ImageCount}, profile={scan.ActiveCustomerProfile}");

            return scan;
        }

        /// <summary>
        /// 导出前门禁预检：与 BuildAsync 使用相同的扫描范围（含 Markdown 引用的本地图片元数据/SVG 扫描），
        /// 避免 UI 预检与导出阶段门禁结论不一致。
        /// </summary>
        public ScanResult ScanForBuild(string sourcePath, ScanOptions options = null)
        {
            var engine = new RuleEngine(options);
            var scan = engine.ScanPath(sourcePath);
            string sourceDir = string.IsNullOrWhiteSpace(scan.SourcePath)
                ? string.Empty
                : (File.Exists(scan.SourcePath) ? (Path.GetDirectoryName(scan.SourcePath) ?? string.Empty) : scan.SourcePath);
            ScanBuildImages(engine, scan, sourceDir);
            return scan;
        }

        public SanitizeResult Sanitize(
            string sourcePath,
            string outputDir,
            ScanOptions options,
            string mapsDir,
            bool encryptMapsWithDpapi = true,
            int mapRetentionDays = 7)
        {
            var sanitizer = new TextSanitizer();
            return sanitizer.SanitizeToDirectory(sourcePath, outputDir, options, mapsDir, encryptMapsWithDpapi, mapRetentionDays);
        }

        private static void ScanBuildImages(RuleEngine engine, ScanResult scan, string sourceDir)
        {
            if (scan == null || scan.ImageFiles == null || scan.ImageFiles.Count == 0) return;
            var extra = new List<ScanFinding>();
            foreach (var raw in scan.ImageFiles)
            {
                if (string.IsNullOrWhiteSpace(raw)) continue;
                string decoded = Uri.UnescapeDataString(raw.Trim());
                if (decoded.StartsWith("http://", StringComparison.OrdinalIgnoreCase)
                    || decoded.StartsWith("https://", StringComparison.OrdinalIgnoreCase)
                    || decoded.StartsWith("data:", StringComparison.OrdinalIgnoreCase))
                    continue;

                string fullPath;
                try
                {
                    fullPath = Path.GetFullPath(Path.IsPathRooted(decoded)
                        ? decoded
                        : Path.Combine(sourceDir, decoded.Replace('/', Path.DirectorySeparatorChar)));
                }
                catch (Exception)
                {
                    continue;
                }
                if (!File.Exists(fullPath)) continue;

                if (string.IsNullOrWhiteSpace(sourceDir)
                    || !DocForgePaths.IsSameOrSubPath(fullPath, Path.GetFullPath(sourceDir)))
                {
                    extra.Add(new ScanFinding
                    {
                        FilePath = fullPath,
                        RelativePath = raw,
                        RuleId = "S-04-IMAGE-OUTSIDE-SOURCE",
                        RuleGroup = "S-04",
                        RuleName = "引用了源目录之外的图片",
                        Severity = ScanSeverity.Warning,
                        Replacement = ReplacementKind.None,
                        MaskedPreview = raw,
                        Message = "Markdown 引用了源目录之外的本地图片，导出时已拒绝读取并跳过嵌入（防止越界读取敏感文件）。",
                        SuggestedAction = "将图片复制到文档所在目录后再引用。",
                        ManualReviewRequired = true
                    });
                    continue;
                }

                try
                {
                    extra.AddRange(engine.ScanImageFile(fullPath, raw));
                }
                catch (Exception ex)
                {
                    AuditLog.Warn($"扫描图片失败，已跳过 {raw}: {ex.Message}");
                }
            }
            if (extra.Count > 0) scan.Findings.AddRange(extra);
        }

        public async Task<BuildResult> BuildAsync(BuildRequest request, CancellationToken ct = default)
        {
            if (request == null) throw new ArgumentNullException(nameof(request));
            if (string.IsNullOrWhiteSpace(request.InputMarkdownPath) || !File.Exists(request.InputMarkdownPath))
                throw new FileNotFoundException("找不到输入 Markdown 文件。", request.InputMarkdownPath);
            if (string.IsNullOrWhiteSpace(request.OutputDir))
                throw new ArgumentException("必须指定独立输出目录。", nameof(request));

            string fullInput = Path.GetFullPath(request.InputMarkdownPath);
            string fullOutput = Path.GetFullPath(request.OutputDir);
            TextSanitizer.EnsureIndependentOutput(fullInput, fullOutput);

            if (!string.IsNullOrWhiteSpace(request.MapsDir) && DocForgePaths.IsSameOrSubPath(request.MapsDir, fullOutput))
                throw new InvalidOperationException("安全拦截：脱敏映射表目录禁止位于交付输出目录内。");

            var template = request.Template ?? TemplateStore.CreateBuiltInDefault();
            var effectiveScanOpts = new ScanOptions
            {
                TargetCustomerProfile = !string.IsNullOrWhiteSpace(request.ScanOptions?.TargetCustomerProfile)
                    ? request.ScanOptions.TargetCustomerProfile
                    : (template.Manifest?.CustomerProfile ?? string.Empty),
                CustomRules = request.ScanOptions?.CustomRules ?? new CustomRulesConfig(),
                ExtraDenyTerms = request.ScanOptions?.ExtraDenyTerms ?? new List<string>(),
                EscalatePiiToBlock = request.ScanOptions?.EscalatePiiToBlock ?? false,
                EntropyThreshold = request.ScanOptions?.EntropyThreshold ?? 4.0,
                ExcludeOutputDir = fullOutput
            };

            var engine = new RuleEngine(effectiveScanOpts);
            var scan = engine.ScanPath(fullInput);

            string markdown = RuleEngine.ReadTextReadOnly(fullInput) ?? string.Empty;
            string mapFilePath = string.Empty;
            bool sanitizedInPipeline = false;

            if (request.SanitizeBeforeExport)
            {
                var mapper = new ConsistentMapper();
                var sanitizer = new TextSanitizer();
                var fileFindings = scan.Findings.Where(f => !f.IsIgnored).ToList();
                markdown = sanitizer.SanitizeText(
                    markdown,
                    fileFindings,
                    mapper,
                    out int replaced,
                    out int manualBlocks,
                    out _,
                    Path.GetFileName(fullInput),
                    maskOriginalInDiff: true);

                sanitizedInPipeline = replaced > 0;
                if (mapper.EntryCount > 0 && !string.IsNullOrWhiteSpace(request.MapsDir))
                {
                    var table = mapper.ExportTable(fullInput, effectiveScanOpts.TargetCustomerProfile);
                    mapFilePath = MapStore.Save(table, request.MapsDir, fullOutput, request.EncryptMapsWithDpapi, request.MapRetentionDays);
                }

                // 脱敏后重新扫描内存正文（特别拦截未人工处理的 S-05 跨客户残留！）
                var rescanFindings = engine.ScanText(markdown, fullInput, Path.GetFileName(fullInput));
                scan.Findings = rescanFindings;
            }

            // 嵌入前扫描 Markdown 引用的本地图片：SVG 按文本扫描、位图提取元数据字符串扫描；
            // 位于源目录之外的图片不读取内容，仅记录警告（导出器同样会拒绝嵌入）。
            ScanBuildImages(engine, scan, Path.GetDirectoryName(fullInput) ?? string.Empty);

            if (scan.HasBlockingFindings)
            {
                bool exempted = request.AllowBlockedWithExemption && !string.IsNullOrWhiteSpace(request.ExemptionReason);
                if (!exempted)
                {
                    AuditLog.RecordAction(
                        "BUILD_BLOCKED",
                        $"blocks={scan.BlockCount}, template={template.Manifest.Id}, input={Path.GetFileName(fullInput)}");

                    return new BuildResult
                    {
                        Success = false,
                        BlockedByGate = true,
                        TemplateId = template.Manifest.Id,
                        MapFilePath = mapFilePath,
                        SanitizedInPipeline = sanitizedInPipeline,
                        ScanResult = scan,
                        Message = $"敏感扫描门禁拦截：仍存在 {scan.BlockCount} 项阻断级告警，请先脱敏处理或填写豁免原因后再导出。"
                    };
                }
            }

            string sourceDir = Path.GetDirectoryName(fullInput) ?? string.Empty;
            string baseName = Path.GetFileNameWithoutExtension(fullInput);
            if (sanitizedInPipeline) baseName += ".sanitized";

            var composer = new OoxmlComposer();
            var composed = await composer.ComposeAsync(
                markdown,
                template,
                new ComposeOptions
                {
                    SourceDirectory = sourceDir,
                    FallbackTitle = Path.GetFileNameWithoutExtension(fullInput),
                    TargetCustomerName = effectiveScanOpts.TargetCustomerProfile,
                    IncludeCover = request.IncludeCover,
                    IncludeToc = request.IncludeToc,
                    RenderMermaid = request.RenderMermaid,
                    MermaidRenderer = request.MermaidRenderer
                },
                ct);

            Directory.CreateDirectory(fullOutput);
            string docxPath = Path.Combine(fullOutput, baseName + ".docx");
            AtomicFile.WriteAllBytes(docxPath, composed.DocxBytes, writeBackup: false);

            string htmlPath = string.Empty;
            if (request.ExportHtml)
            {
                string html = HtmlExporter.Export(
                    markdown,
                    template.Manifest,
                    composed.MermaidCache,
                    sourceDir,
                    Path.GetFileNameWithoutExtension(fullInput),
                    effectiveScanOpts.TargetCustomerProfile,
                    request.IncludeCover,
                    request.IncludeToc);
                htmlPath = Path.Combine(fullOutput, baseName + ".html");
                AtomicFile.WriteAllText(htmlPath, html, writeBackup: false);
            }

            var warnings = new List<string>(composed.Warnings);
            if (scan.ImageCount > 0) warnings.Add(scan.ImageReminder);

            string exemptText = request.AllowBlockedWithExemption ? (request.ExemptionReason ?? string.Empty).Trim() : string.Empty;
            AuditLog.RecordAction(
                "BUILD",
                $"template={template.Manifest.Id}, sanitized={sanitizedInPipeline}, blocks={scan.BlockCount}, warnings={scan.WarningCount}, images={scan.ImageCount}, mermaid={composed.MermaidRenderedCount}/{composed.MermaidTotalCount}, exempt={(exemptText.Length > 0 ? exemptText : "none")}, out={docxPath}");

            return new BuildResult
            {
                Success = true,
                BlockedByGate = false,
                Message = "交付文档导出成功。",
                OutputDocxPath = docxPath,
                OutputHtmlPath = htmlPath,
                MapFilePath = mapFilePath,
                TemplateId = template.Manifest.Id,
                ExemptionReason = exemptText,
                SanitizedInPipeline = sanitizedInPipeline,
                EmbeddedImageCount = composed.EmbeddedImageCount,
                MermaidTotalCount = composed.MermaidTotalCount,
                MermaidRenderedCount = composed.MermaidRenderedCount,
                MermaidFallbackCount = composed.MermaidFallbackCount,
                ScanResult = scan,
                Warnings = warnings
            };
        }
    }
}
