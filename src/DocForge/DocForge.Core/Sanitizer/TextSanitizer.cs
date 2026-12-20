using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using DocForge.Core.Config;
using DocForge.Core.Scanning;

namespace DocForge.Core.Sanitizer
{
    public sealed class SanitizeFileOutcome
    {
        public string SourceFilePath { get; set; } = string.Empty;
        public string RelativePath { get; set; } = string.Empty;
        public string OutputFilePath { get; set; } = string.Empty;
        public int ReplacedCount { get; set; }
        public int ManualReviewBlockCount { get; set; }
        public List<DiffLine> DiffLines { get; set; } = new List<DiffLine>();
    }

    public sealed class SanitizeResult
    {
        public string SessionId { get; set; } = string.Empty;
        public string SourcePath { get; set; } = string.Empty;
        public string OutputDir { get; set; } = string.Empty;
        public string MapFilePath { get; set; } = string.Empty;
        public int TotalFiles { get; set; }
        public int ModifiedFiles { get; set; }
        public int TotalReplacements { get; set; }
        public int UnresolvedManualReviewBlocks { get; set; }
        public int UniqueEntitiesMapped { get; set; }
        public List<string> ImageFiles { get; set; } = new List<string>();
        /// <summary>扫描阶段跳过、未复制到脱敏副本目录的非文本/二进制文件（相对路径）。</summary>
        public List<string> UncopiedFiles { get; set; } = new List<string>();
        /// <summary>含敏感命中但未自动脱敏的 OOXML 文件（.docx/.xlsx/.pptx），需人工处理后外发。</summary>
        public List<string> UnsanitizedOoxmlFiles { get; set; } = new List<string>();
        /// <summary>超过扫描上限被截断的文件，未生成脱敏副本（避免未扫描尾部被原样带出）。</summary>
        public List<string> UnsanitizedTruncatedFiles { get; set; } = new List<string>();
        public List<SanitizeFileOutcome> Files { get; set; } = new List<SanitizeFileOutcome>();
        public ScanResult ScanBefore { get; set; } = new ScanResult();

        public string ImageReminder => ImageFiles.Count > 0
            ? $"检测到 {ImageFiles.Count} 张图片，未自动打码，请人工确认无敏感截图。"
            : string.Empty;

        public string UncopiedReminder
        {
            get
            {
                if (UncopiedFiles.Count == 0) return string.Empty;
                string preview = string.Join("、", UncopiedFiles.Take(5));
                if (UncopiedFiles.Count > 5) preview += $" 等 {UncopiedFiles.Count} 个";
                return $"另有 {UncopiedFiles.Count} 个非文本/二进制文件未复制也未扫描（{preview}），输出目录不是完整交付包，请人工确认后再外发。";
            }
        }

        public string UnsanitizedOoxmlReminder
        {
            get
            {
                if (UnsanitizedOoxmlFiles.Count == 0) return string.Empty;
                string preview = string.Join("、", UnsanitizedOoxmlFiles.Take(5));
                if (UnsanitizedOoxmlFiles.Count > 5) preview += $" 等 {UnsanitizedOoxmlFiles.Count} 个";
                return $"{UnsanitizedOoxmlFiles.Count} 个 Office 文档含敏感命中、未生成脱敏副本（{preview}），请在 Word/Excel 中手工脱敏后再外发。";
            }
        }

        public string UnsanitizedTruncatedReminder
        {
            get
            {
                if (UnsanitizedTruncatedFiles.Count == 0) return string.Empty;
                string preview = string.Join("、", UnsanitizedTruncatedFiles.Take(5));
                if (UnsanitizedTruncatedFiles.Count > 5) preview += $" 等 {UnsanitizedTruncatedFiles.Count} 个";
                return $"{UnsanitizedTruncatedFiles.Count} 个文件超过扫描上限被截断、未生成脱敏副本（{preview}），请拆分或人工复核后再外发。";
            }
        }
    }

    /// <summary>
    /// 文本与目录一致性脱敏器：
    /// 1. 源文件严格只读，脱敏副本一律写入独立输出目录；
    /// 2. S-01~S-04 使用 ConsistentMapper 做跨文件一致替换（保留 S-02 协议与键名结构）；
    /// 3. S-05（跨客户防串名/自定义禁用词）默认不盲目替换，标记为待人工复核阻断项。
    /// </summary>
    public sealed class TextSanitizer
    {
        public string SanitizeText(
            string text,
            List<ScanFinding> findings,
            ConsistentMapper mapper,
            out int replacedCount,
            out int manualReviewBlocks,
            out List<DiffLine> diffLines,
            string relativePath = "input.md",
            bool maskOriginalInDiff = true)
        {
            replacedCount = 0;
            manualReviewBlocks = 0;
            if (string.IsNullOrEmpty(text))
            {
                diffLines = new List<DiffLine>();
                return text ?? string.Empty;
            }

            var active = (findings ?? new List<ScanFinding>())
                .Where(f => !f.IsIgnored)
                .OrderByDescending(f => f.StartOffset)
                .ToList();

            var sb = new StringBuilder(text);
            var lineRuleTags = new Dictionary<int, List<string>>();
            var maskedOriginalBuilder = maskOriginalInDiff ? new StringBuilder(text) : null;

            // 先统计 manualReview，并按从后往前顺序替换避免偏移失效
            for (int i = 0; i < active.Count; i++)
            {
                var finding = active[i];
                if (finding.Replacement == ReplacementKind.ManualReview || finding.Replacement == ReplacementKind.None)
                {
                    if (finding.Severity == ScanSeverity.Block) manualReviewBlocks++;
                    continue;
                }

                if (finding.StartOffset < 0 || finding.StartOffset + finding.Length > sb.Length)
                    continue;

                string replacement = mapper.GetOrCreate(finding.Replacement, finding.MatchedValue);
                sb.Remove(finding.StartOffset, finding.Length);
                sb.Insert(finding.StartOffset, replacement);
                replacedCount++;

                if (maskedOriginalBuilder != null && finding.StartOffset + finding.Length <= maskedOriginalBuilder.Length)
                {
                    maskedOriginalBuilder.Remove(finding.StartOffset, finding.Length);
                    maskedOriginalBuilder.Insert(finding.StartOffset, finding.MaskedPreview);
                }

                if (!lineRuleTags.TryGetValue(finding.Line, out var tags))
                {
                    tags = new List<string>();
                    lineRuleTags[finding.Line] = tags;
                }
                if (!tags.Contains(finding.RuleGroup)) tags.Add(finding.RuleGroup);
            }

            string sanitized = sb.ToString();
            string diffSource = maskedOriginalBuilder != null ? maskedOriginalBuilder.ToString() : text;
            diffLines = DiffBuilder.BuildChangedLines(relativePath, diffSource, sanitized, lineRuleTags);
            return sanitized;
        }

        public static HashSet<string> GetTruncatedFiles(ScanResult scan)
        {
            var set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (scan?.Findings == null) return set;
            foreach (var f in scan.Findings)
            {
                if (string.Equals(f.RuleId, "S-00-FILE-TRUNCATED", StringComparison.OrdinalIgnoreCase)
                    || string.Equals(f.RuleId, "S-00-OOXML-TRUNCATED", StringComparison.OrdinalIgnoreCase))
                {
                    if (!string.IsNullOrEmpty(f.FilePath)) set.Add(f.FilePath);
                }
            }
            return set;
        }

        public SanitizeResult Preview(string sourcePath, ScanOptions scanOptions, ConsistentMapper mapper = null)
        {
            var activeMapper = mapper ?? new ConsistentMapper();
            var engine = new RuleEngine(scanOptions);
            var scan = engine.ScanPath(sourcePath);

            var result = new SanitizeResult
            {
                SessionId = activeMapper.SessionId,
                SourcePath = scan.SourcePath,
                ScanBefore = scan,
                ImageFiles = new List<string>(scan.ImageFiles),
                UncopiedFiles = new List<string>(scan.SkippedFiles)
            };

            var byFile = scan.Findings
                .GroupBy(f => f.FilePath, StringComparer.OrdinalIgnoreCase)
                .ToDictionary(g => g.Key, g => g.ToList(), StringComparer.OrdinalIgnoreCase);
            var ooxmlSet = new HashSet<string>(scan.OoxmlFiles ?? new List<string>(), StringComparer.OrdinalIgnoreCase);
            var truncatedFiles = GetTruncatedFiles(scan);

            foreach (var file in scan.ScannedFiles)
            {
                string rel = File.Exists(scan.SourcePath)
                    ? Path.GetFileName(file)
                    : Path.GetRelativePath(scan.SourcePath, file);
                byFile.TryGetValue(file, out var fileFindings);

                // OOXML 为 zip 二进制，不能按文本解码/回写；如实标记为未自动脱敏
                if (ooxmlSet.Contains(file))
                {
                    var ooxmlFindings = (fileFindings ?? new List<ScanFinding>()).Where(f => !f.IsIgnored).ToList();
                    if (ooxmlFindings.Count > 0)
                    {
                        result.UnsanitizedOoxmlFiles.Add(rel);
                        result.Files.Add(new SanitizeFileOutcome
                        {
                            SourceFilePath = file,
                            RelativePath = rel,
                            ReplacedCount = 0,
                            ManualReviewBlockCount = ooxmlFindings.Count(f => f.Severity == ScanSeverity.Block),
                            DiffLines = new List<DiffLine>()
                        });
                    }
                    else
                    {
                        result.Files.Add(new SanitizeFileOutcome
                        {
                            SourceFilePath = file,
                            RelativePath = rel,
                            DiffLines = new List<DiffLine>()
                        });
                    }
                    result.TotalFiles++;
                    if (ooxmlFindings.Count > 0)
                    {
                        result.UnresolvedManualReviewBlocks += ooxmlFindings.Count(f => f.Severity == ScanSeverity.Block);
                    }
                    continue;
                }

                if (truncatedFiles.Contains(file))
                {
                    result.UnsanitizedTruncatedFiles.Add(rel);
                    result.Files.Add(new SanitizeFileOutcome
                    {
                        SourceFilePath = file,
                        RelativePath = rel,
                        ManualReviewBlockCount = 1,
                        DiffLines = new List<DiffLine>()
                    });
                    result.TotalFiles++;
                    continue;
                }

                string original = RuleEngine.ReadTextReadOnly(file) ?? string.Empty;
                SanitizeText(
                    original,
                    fileFindings,
                    activeMapper,
                    out int replaced,
                    out int manualBlocks,
                    out var diffs,
                    rel,
                    maskOriginalInDiff: true);

                result.TotalFiles++;
                if (replaced > 0) result.ModifiedFiles++;
                result.TotalReplacements += replaced;
                result.UnresolvedManualReviewBlocks += manualBlocks;
                result.Files.Add(new SanitizeFileOutcome
                {
                    SourceFilePath = file,
                    RelativePath = rel,
                    ReplacedCount = replaced,
                    ManualReviewBlockCount = manualBlocks,
                    DiffLines = diffs
                });
            }

            result.UniqueEntitiesMapped = activeMapper.EntryCount;
            return result;
        }

        public SanitizeResult SanitizeToDirectory(
            string sourcePath,
            string outputDir,
            ScanOptions scanOptions,
            string mapsDir,
            bool encryptMapsWithDpapi = true,
            int mapRetentionDays = 7)
        {
            if (string.IsNullOrWhiteSpace(outputDir))
                throw new ArgumentException("必须指定独立的脱敏输出目录。", nameof(outputDir));

            string fullSource = Path.GetFullPath(sourcePath);
            string fullOutput = Path.GetFullPath(outputDir);
            EnsureIndependentOutput(fullSource, fullOutput);

            if (!string.IsNullOrWhiteSpace(mapsDir) && DocForgePaths.IsSameOrSubPath(mapsDir, fullOutput))
                throw new InvalidOperationException("安全拦截：脱敏映射表目录绝不能位于交付输出目录内。");

            var effectiveScanOptions = new ScanOptions
            {
                TargetCustomerProfile = scanOptions?.TargetCustomerProfile ?? string.Empty,
                CustomRules = scanOptions?.CustomRules ?? new CustomRulesConfig(),
                ExtraDenyTerms = scanOptions?.ExtraDenyTerms ?? new List<string>(),
                EscalatePiiToBlock = scanOptions?.EscalatePiiToBlock ?? false,
                EntropyThreshold = scanOptions?.EntropyThreshold ?? 4.0,
                ExcludeOutputDir = fullOutput
            };

            var mapper = new ConsistentMapper();
            var engine = new RuleEngine(effectiveScanOptions);
            var scan = engine.ScanPath(fullSource);

            Directory.CreateDirectory(fullOutput);

            var result = new SanitizeResult
            {
                SessionId = mapper.SessionId,
                SourcePath = fullSource,
                OutputDir = fullOutput,
                ScanBefore = scan,
                ImageFiles = new List<string>(scan.ImageFiles),
                UncopiedFiles = new List<string>(scan.SkippedFiles)
            };

            var byFile = scan.Findings
                .GroupBy(f => f.FilePath, StringComparer.OrdinalIgnoreCase)
                .ToDictionary(g => g.Key, g => g.ToList(), StringComparer.OrdinalIgnoreCase);
            var ooxmlSet = new HashSet<string>(scan.OoxmlFiles ?? new List<string>(), StringComparer.OrdinalIgnoreCase);
            var truncatedFiles = GetTruncatedFiles(scan);

            foreach (var file in scan.ScannedFiles)
            {
                string original = RuleEngine.ReadTextReadOnly(file, out var sourceEncoding, out bool sourceHasBom) ?? string.Empty;
                string rel = File.Exists(fullSource)
                    ? Path.GetFileName(file)
                    : Path.GetRelativePath(fullSource, file);
                string destFile = Path.Combine(fullOutput, rel);
                string destDir = Path.GetDirectoryName(destFile);
                if (!string.IsNullOrEmpty(destDir)) Directory.CreateDirectory(destDir);

                byFile.TryGetValue(file, out var fileFindings);

                // OOXML 为 zip 二进制：不能按文本解码/回写（会写坏副本）；原样复制并明确标记未脱敏
                if (ooxmlSet.Contains(file))
                {
                    var ooxmlFindings = (fileFindings ?? new List<ScanFinding>()).Where(f => !f.IsIgnored).ToList();
                    result.TotalFiles++;
                    if (ooxmlFindings.Count > 0)
                    {
                        result.UnsanitizedOoxmlFiles.Add(rel);
                        result.UnresolvedManualReviewBlocks += ooxmlFindings.Count(f => f.Severity == ScanSeverity.Block);
                    }
                    else
                    {
                        try { File.Copy(file, destFile, overwrite: true); }
                        catch (IOException) { }
                    }
                    result.Files.Add(new SanitizeFileOutcome
                    {
                        SourceFilePath = file,
                        RelativePath = rel,
                        OutputFilePath = ooxmlFindings.Count > 0 ? string.Empty : destFile,
                        ReplacedCount = 0,
                        ManualReviewBlockCount = ooxmlFindings.Count(f => f.Severity == ScanSeverity.Block),
                        DiffLines = new List<DiffLine>()
                    });
                    continue;
                }

                // 超过扫描上限被截断的文件：不生成脱敏副本，避免未扫描尾部被原样带出
                if (truncatedFiles.Contains(file))
                {
                    result.UnsanitizedTruncatedFiles.Add(rel);
                    result.TotalFiles++;
                    result.UnresolvedManualReviewBlocks++;
                    result.Files.Add(new SanitizeFileOutcome
                    {
                        SourceFilePath = file,
                        RelativePath = rel,
                        ManualReviewBlockCount = 1,
                        DiffLines = new List<DiffLine>()
                    });
                    continue;
                }

                string sanitized = SanitizeText(
                    original,
                    fileFindings,
                    mapper,
                    out int replaced,
                    out int manualBlocks,
                    out var diffs,
                    rel,
                    maskOriginalInDiff: true);

                // 按源文件原编码回写（GB18030 / UTF-16 不再被强制转成 UTF-8 造成乱码）
                byte[] outBytes = TextEncodingHelper.Encode(sanitized, sourceEncoding, sourceHasBom);
                File.WriteAllBytes(destFile, outBytes);

                result.TotalFiles++;
                if (replaced > 0) result.ModifiedFiles++;
                result.TotalReplacements += replaced;
                result.UnresolvedManualReviewBlocks += manualBlocks;
                result.Files.Add(new SanitizeFileOutcome
                {
                    SourceFilePath = file,
                    RelativePath = rel,
                    OutputFilePath = destFile,
                    ReplacedCount = replaced,
                    ManualReviewBlockCount = manualBlocks,
                    DiffLines = diffs
                });
            }

            result.UniqueEntitiesMapped = mapper.EntryCount;

            if (mapper.EntryCount > 0 && !string.IsNullOrWhiteSpace(mapsDir))
            {
                var table = mapper.ExportTable(fullSource, effectiveScanOptions.TargetCustomerProfile);
                result.MapFilePath = MapStore.Save(table, mapsDir, fullOutput, encryptMapsWithDpapi, mapRetentionDays);
            }

            AuditLog.RecordAction(
                "SANITIZE",
                $"session={mapper.SessionId}, files={result.TotalFiles}, modified={result.ModifiedFiles}, replaced={result.TotalReplacements}, manualBlocks={result.UnresolvedManualReviewBlocks}, uncopied={result.UncopiedFiles.Count}, out={fullOutput}");

            return result;
        }

        public static void EnsureIndependentOutput(string fullSourcePath, string fullOutputDir)
        {
            if (File.Exists(fullSourcePath))
            {
                string sourceDir = Path.GetDirectoryName(fullSourcePath) ?? string.Empty;
                if (!string.IsNullOrEmpty(sourceDir)
                    && string.Equals(
                        Path.GetFullPath(sourceDir).TrimEnd(Path.DirectorySeparatorChar),
                        Path.GetFullPath(fullOutputDir).TrimEnd(Path.DirectorySeparatorChar),
                        StringComparison.OrdinalIgnoreCase))
                {
                    throw new InvalidOperationException("安全拦截：输出目录不能与源文件所在目录相同，请选择独立输出目录以保护源文件只读。");
                }
            }
            else if (Directory.Exists(fullSourcePath))
            {
                if (DocForgePaths.IsSameOrSubPath(fullOutputDir, fullSourcePath))
                {
                    throw new InvalidOperationException("安全拦截：输出目录不能等于或位于源目录之内，请选择独立输出目录。");
                }
            }
        }
    }
}
