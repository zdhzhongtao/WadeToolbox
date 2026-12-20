using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using DocForge.Core.Config;
using DocForge.Core.Packager;

namespace DocForge.Core.Scanning
{
    public sealed class ScanOptions
    {
        public string TargetCustomerProfile { get; set; } = string.Empty;
        public CustomRulesConfig CustomRules { get; set; } = new CustomRulesConfig();
        public List<string> ExtraDenyTerms { get; set; } = new List<string>();
        public bool EscalatePiiToBlock { get; set; }
        public string ExcludeOutputDir { get; set; } = string.Empty;
        public double EntropyThreshold { get; set; } = 4.0;
    }

    /// <summary>
    /// S-01~S-05 外发前敏感信息与跨客户防串名扫描引擎。
    /// 严格只读：仅以 FileShare.ReadWrite 只读打开源文件，绝不产生任何写入。
    /// </summary>
    public sealed class RuleEngine
    {
        /// <summary>单文件扫描读取上限（默认 8 MB），超出后仅扫描前半部分并给出警告，避免大日志占满内存。</summary>
        public const long MaxScanFileBytes = 8L * 1024 * 1024;
        private const long MaxImageScanBytes = 4L * 1024 * 1024;
        private const int MaxImageMetadataChars = 200_000;

        public static readonly HashSet<string> SupportedTextExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".md", ".markdown", ".txt", ".json", ".xml", ".csv",
            ".ps1", ".psm1", ".cs", ".config", ".yaml", ".yml", ".ini", ".env"
        };

        public static readonly HashSet<string> ImageExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".tif", ".tiff"
        };

        private static readonly HashSet<string> SkippedDirectories = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".git", "bin", "obj", "node_modules", ".vs", ".idea", "__pycache__"
        };

        private static readonly HashSet<string> SafeEmailDomains = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "example.com", "example.org", "example.net", "invalid", "localhost"
        };

        public static readonly TimeSpan RegexTimeout = TimeSpan.FromSeconds(2);

        private static Regex CreateRegex(string pattern)
        {
            return new Regex(pattern, RegexOptions.Compiled, RegexTimeout);
        }

        private static Regex CreateRegex(string pattern, RegexOptions options)
        {
            return new Regex(pattern, options, RegexTimeout);
        }

        private static readonly Regex IgnoreMarker = CreateRegex(
            @"(?:<!--\s*docforge-ignore\s*-->|//\s*docforge-ignore\b|#\s*docforge-ignore\b)",
            RegexOptions.Compiled | RegexOptions.IgnoreCase);

        private static readonly Regex MarkdownImageRegex = CreateRegex(
            @"!\[[^\]]*\]\(\s*(?:<([^>]+)>|([^)\s""']+))",
            RegexOptions.Compiled);

        private static readonly Regex ConnectionContextRegex = CreateRegex(
            @"(?i)\b(?:server|data\s+source|host|initial\s+catalog|database|user\s+id|uid|provider|driver)\s*=",
            RegexOptions.Compiled);

        private static readonly Regex CjkRegex = CreateRegex(@"[\u4E00-\u9FFF]", RegexOptions.Compiled);

        private static readonly int[] IdWeights = { 7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2 };
        private static readonly char[] IdCheckChars = { '1', '0', 'X', '9', '8', '7', '6', '5', '4', '3', '2' };

        private readonly List<SecretRule> _rules;
        private readonly HashSet<string> _allowValues;
        private readonly List<Regex> _allowPatterns;
        private readonly ScanOptions _options;

        public RuleEngine(ScanOptions options = null)
        {
            _options = options ?? new ScanOptions();
            _allowValues = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            _allowPatterns = new List<Regex>();

            var custom = _options.CustomRules ?? new CustomRulesConfig();
            if (custom.AllowlistValues != null)
            {
                foreach (var v in custom.AllowlistValues)
                {
                    if (!string.IsNullOrWhiteSpace(v)) _allowValues.Add(v.Trim());
                }
            }
            if (custom.AllowlistPatterns != null)
            {
                foreach (var p in custom.AllowlistPatterns)
                {
                    if (string.IsNullOrWhiteSpace(p)) continue;
                    try { _allowPatterns.Add(new Regex(p, RegexOptions.Compiled | RegexOptions.IgnoreCase, RegexTimeout)); }
                    catch (ArgumentException) { }
                }
            }

            _rules = BuildRules(_options);
        }

        public ScanResult ScanPath(string sourcePath)
        {
            if (string.IsNullOrWhiteSpace(sourcePath))
                throw new ArgumentException("请输入待扫描的文件或目录路径。", nameof(sourcePath));

            string fullPath = Path.GetFullPath(sourcePath);
            var sw = Stopwatch.StartNew();
            var result = new ScanResult
            {
                SourcePath = fullPath,
                ActiveCustomerProfile = _options.TargetCustomerProfile ?? string.Empty
            };

            if (File.Exists(fullPath))
            {
                string baseDir = Path.GetDirectoryName(fullPath) ?? string.Empty;
                ScanSingleFile(fullPath, baseDir, result, collectReferencedImages: true);
            }
            else if (Directory.Exists(fullPath))
            {
                EnumerateAndScanDirectory(fullPath, fullPath, result);
            }
            else
            {
                throw new FileNotFoundException("找不到指定的源文件或目录。", fullPath);
            }

            sw.Stop();
            result.DurationMs = sw.ElapsedMilliseconds;
            result.Findings = result.Findings
                .OrderBy(f => f.RelativePath, StringComparer.OrdinalIgnoreCase)
                .ThenBy(f => f.Line)
                .ThenBy(f => f.Column)
                .ToList();
            result.ImageFiles = result.ImageFiles
                .Distinct(StringComparer.OrdinalIgnoreCase)
                .OrderBy(p => p, StringComparer.OrdinalIgnoreCase)
                .ToList();
            return result;
        }

        public List<ScanFinding> ScanText(string text, string filePath = "input.md", string relativePath = null)
        {
            string rel = relativePath ?? Path.GetFileName(filePath ?? "input.md");
            var findings = new List<ScanFinding>();
            if (string.IsNullOrEmpty(text)) return findings;

            var lines = SplitLinesWithOffsets(text);
            bool prevLineIgnored = false;

            for (int idx = 0; idx < lines.Count; idx++)
            {
                var lineInfo = lines[idx];
                string line = lineInfo.Text;
                bool currentLineHasIgnore = SafeIsMatch(IgnoreMarker, line, false);
                bool ignoreThisLine = currentLineHasIgnore || prevLineIgnored;
                // 若上一行仅含忽略注释（trim 后就是注释），则作用于紧随其后的下一行
                prevLineIgnored = currentLineHasIgnore && IsStandaloneIgnoreLine(line);

                var lineMatches = new List<ScanFinding>();
                ApplyRulesToLine(line, lineInfo.LineNumber, lineInfo.StartOffset, filePath, rel, ignoreThisLine, lineMatches);
                ApplyHighEntropyToLine(line, lineInfo.LineNumber, lineInfo.StartOffset, filePath, rel, ignoreThisLine, lineMatches);

                findings.AddRange(DeduplicateOverlaps(lineMatches));
            }

            return findings;
        }

        private void EnumerateAndScanDirectory(string rootDir, string currentDir, ScanResult result)
        {
            if (!string.IsNullOrWhiteSpace(_options.ExcludeOutputDir)
                && DocForgePaths.IsSameOrSubPath(currentDir, _options.ExcludeOutputDir))
                return;

            foreach (var file in Directory.EnumerateFiles(currentDir).OrderBy(p => p, StringComparer.OrdinalIgnoreCase))
            {
                string ext = Path.GetExtension(file);
                if (ImageExtensions.Contains(ext))
                {
                    result.ImageFiles.Add(Path.GetRelativePath(rootDir, file));
                    continue;
                }

                // F-08：.docx/.xlsx/.pptx 等 OOXML 交付物解压内部 XML 反向扫敏，不再简单当二进制跳过
                if (OoxmlReverseScanner.SupportedExtensions.Contains(ext))
                {
                    ScanOoxmlFile(file, rootDir, result);
                    continue;
                }

                if (!SupportedTextExtensions.Contains(ext))
                {
                    result.SkippedBinaryCount++;
                    result.SkippedFiles.Add(Path.GetRelativePath(rootDir, file));
                    continue;
                }

                ScanSingleFile(file, rootDir, result, collectReferencedImages: false);
            }

            foreach (var subDir in Directory.EnumerateDirectories(currentDir).OrderBy(p => p, StringComparer.OrdinalIgnoreCase))
            {
                string name = Path.GetFileName(subDir);
                if (SkippedDirectories.Contains(name)) continue;
                EnumerateAndScanDirectory(rootDir, subDir, result);
            }
        }

        private void ScanSingleFile(string filePath, string baseDir, ScanResult result, bool collectReferencedImages)
        {
            string ext = Path.GetExtension(filePath);
            if (ImageExtensions.Contains(ext))
            {
                result.ImageFiles.Add(string.IsNullOrEmpty(baseDir) ? filePath : Path.GetRelativePath(baseDir, filePath));
                return;
            }

            if (OoxmlReverseScanner.SupportedExtensions.Contains(ext))
            {
                ScanOoxmlFile(filePath, baseDir, result);
                return;
            }

            string text = TryReadTextForScan(filePath, out _, out _, out bool truncated, MaxScanFileBytes);
            string rel = string.IsNullOrEmpty(baseDir) ? Path.GetFileName(filePath) : Path.GetRelativePath(baseDir, filePath);
            if (text == null)
            {
                result.SkippedBinaryCount++;
                if (!string.IsNullOrEmpty(rel)) result.SkippedFiles.Add(rel);
                return;
            }

            result.ScannedFiles.Add(filePath);
            result.ScannedFileCount++;

            if (collectReferencedImages && (ext.Equals(".md", StringComparison.OrdinalIgnoreCase) || ext.Equals(".markdown", StringComparison.OrdinalIgnoreCase)))
            {
                CollectReferencedImages(text, baseDir, result);
            }

            if (truncated)
            {
                result.Findings.Add(new ScanFinding
                {
                    FilePath = filePath,
                    RelativePath = rel,
                    Line = 0,
                    Column = 0,
                    StartOffset = 0,
                    Length = 0,
                    RuleId = "S-00-FILE-TRUNCATED",
                    RuleGroup = "S-00",
                    RuleName = "文件超过扫描上限",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.None,
                    MaskedPreview = string.Empty,
                    ContextSnippet = string.Empty,
                    Message = $"文件超过 {MaxScanFileBytes / 1024 / 1024} MB 扫描上限，仅扫描了文件开头部分，未扫描尾部可能含敏感信息，默认阻断外发。",
                    SuggestedAction = "拆分文件或人工复核未扫描部分后再导出，避免遗漏敏感信息。",
                    IsIgnored = false,
                    ManualReviewRequired = true
                });
            }

            result.Findings.AddRange(ScanText(text, filePath, rel));
        }

        /// <summary>
        /// F-08：对 .docx/.xlsx/.pptx 反向解压内部 XML 文本并执行 S-01~S-05 扫描。
        /// 命中位置相对路径记为 “文件!内部部件路径”，可定位到 Word/Excel 内部 XML。
        /// </summary>
        private void ScanOoxmlFile(string filePath, string baseDir, ScanResult result)
        {
            string rel = string.IsNullOrEmpty(baseDir) ? Path.GetFileName(filePath) : Path.GetRelativePath(baseDir, filePath);
            rel = rel.Replace('\\', '/');

            OoxmlExtractResult extracted;
            try
            {
                extracted = OoxmlReverseScanner.ExtractFile(filePath);
            }
            catch (Exception ex) when (ex is InvalidDataException || ex is IOException || ex is UnauthorizedAccessException || ex is NotSupportedException || ex is ArgumentException)
            {
                result.SkippedBinaryCount++;
                result.SkippedFiles.Add(rel);
                result.Findings.Add(new ScanFinding
                {
                    FilePath = filePath,
                    RelativePath = rel,
                    RuleId = "S-00-OOXML-UNREADABLE",
                    RuleGroup = "S-00",
                    RuleName = "OOXML 文档无法解析",
                    Severity = ScanSeverity.Warning,
                    Replacement = ReplacementKind.None,
                    Message = "无法解析 OOXML 文档（可能已损坏或受密码保护），未完成内部文本扫描：" + ex.Message,
                    SuggestedAction = "请在 Office 中解密/另存后再扫描，或人工复核该文档。",
                    ManualReviewRequired = true
                });
                return;
            }

            result.ScannedFiles.Add(filePath);
            result.OoxmlFiles.Add(filePath);
            result.ScannedFileCount++;

            foreach (string warning in extracted.Warnings)
            {
                result.Findings.Add(new ScanFinding
                {
                    FilePath = filePath,
                    RelativePath = rel,
                    RuleId = "S-00-OOXML-PART",
                    RuleGroup = "S-00",
                    RuleName = "OOXML 部件读取告警",
                    Severity = ScanSeverity.Warning,
                    Replacement = ReplacementKind.None,
                    Message = warning,
                    SuggestedAction = "人工复核该文档，或另存为标准格式后再扫描。",
                    ManualReviewRequired = true
                });
            }

            if (extracted.Truncated)
            {
                result.Findings.Add(new ScanFinding
                {
                    FilePath = filePath,
                    RelativePath = rel,
                    RuleId = "S-00-OOXML-TRUNCATED",
                    RuleGroup = "S-00",
                    RuleName = "OOXML 文本超过扫描上限",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.None,
                    Message = "文档内部文本超过扫描上限，仅扫描了前部分内容，未扫描部分可能含敏感信息，默认阻断外发。",
                    SuggestedAction = "拆分文档或人工复核未扫描内容后再导出。",
                    ManualReviewRequired = true
                });
            }

            foreach (var part in extracted.Parts)
            {
                if (string.IsNullOrEmpty(part.Text)) continue;
                string partRel = rel + "!" + part.PartName;
                result.Findings.AddRange(ScanText(part.Text, filePath, partRel));
            }
        }

        /// <summary>
        /// 为交付导出前的本地图片执行有限扫描：SVG 按文本扫描，其它图片提取可打印元数据字符串后按 S-01~S-05 规则扫描。
        /// </summary>
        public List<ScanFinding> ScanImageFile(string imagePath, string relativePath = null)
        {
            var findings = new List<ScanFinding>();
            string rel = relativePath ?? Path.GetFileName(imagePath);
            byte[] bytes;
            try
            {
                using (var fs = new FileStream(imagePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    int toRead = (int)Math.Min(fs.Length, MaxImageScanBytes);
                    bytes = new byte[toRead];
                    int total = 0;
                    while (total < toRead)
                    {
                        int n = fs.Read(bytes, total, toRead - total);
                        if (n <= 0) break;
                        total += n;
                    }
                    if (total != toRead) Array.Resize(ref bytes, total);
                }
            }
            catch (IOException) { return findings; }
            catch (UnauthorizedAccessException) { return findings; }

            string text;
            string ext = Path.GetExtension(imagePath);
            if (ext.Equals(".svg", StringComparison.OrdinalIgnoreCase))
            {
                TextEncodingHelper.TryDecode(bytes, out text, out _, out _);
            }
            else
            {
                text = ExtractPrintableStrings(bytes, MaxImageMetadataChars);
            }

            if (string.IsNullOrWhiteSpace(text)) return findings;
            findings.AddRange(ScanText(text, imagePath, rel));
            return findings;
        }

        private static string ExtractPrintableStrings(byte[] bytes, int maxChars)
        {
            var sb = new StringBuilder(Math.Min(maxChars, 8192));
            int runStart = -1;
            for (int i = 0; i <= bytes.Length; i++)
            {
                bool printable = i < bytes.Length && bytes[i] >= 0x20 && bytes[i] <= 0x7E;
                if (printable)
                {
                    if (runStart < 0) runStart = i;
                    continue;
                }
                if (runStart >= 0)
                {
                    int len = i - runStart;
                    if (len >= 6)
                    {
                        if (sb.Length + len + 1 > maxChars) break;
                        for (int j = runStart; j < i; j++) sb.Append((char)bytes[j]);
                        sb.Append('\n');
                    }
                    runStart = -1;
                }
            }
            return sb.ToString();
        }

        private static void CollectReferencedImages(string markdown, string baseDir, ScanResult result)
        {
            MatchCollection matches;
            try
            {
                matches = MarkdownImageRegex.Matches(markdown);
            }
            catch (RegexMatchTimeoutException)
            {
                return;
            }
            for (int i = 0; i < matches.Count; i++)
            {
                string rawTarget = matches[i].Groups[1].Success
                    ? matches[i].Groups[1].Value
                    : matches[i].Groups[2].Value;
                if (string.IsNullOrWhiteSpace(rawTarget)) continue;
                if (rawTarget.StartsWith("http://", StringComparison.OrdinalIgnoreCase)
                    || rawTarget.StartsWith("https://", StringComparison.OrdinalIgnoreCase)
                    || rawTarget.StartsWith("data:", StringComparison.OrdinalIgnoreCase))
                    continue;

                string unescaped = Uri.UnescapeDataString(rawTarget.Trim());
                result.ImageFiles.Add(unescaped);
            }
        }

        public static string ReadTextReadOnly(string filePath)
        {
            return ReadTextReadOnly(filePath, out _, out _);
        }

        public static string ReadTextReadOnly(string filePath, out Encoding encoding, out bool hasBom)
        {
            return ReadTextCore(filePath, long.MaxValue, out encoding, out hasBom, out _);
        }

        /// <summary>按上限只读读取用于扫描的文本；超限时截断（尽量切在换行处）并通过 truncated 返回 true。</summary>
        public static string TryReadTextForScan(string filePath, out Encoding encoding, out bool hasBom, out bool truncated, long maxBytes = MaxScanFileBytes)
        {
            return ReadTextCore(filePath, maxBytes, out encoding, out hasBom, out truncated);
        }

        private static string ReadTextCore(string filePath, long maxBytes, out Encoding encoding, out bool hasBom, out bool truncated)
        {
            encoding = TextEncodingHelper.Utf8NoBom;
            hasBom = false;
            truncated = false;
            using (var fs = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            {
                // 简单二进制检测（前 4 KB 含 NUL 字节则跳过，UTF-16 BOM 除外）
                byte[] probe = new byte[Math.Min(4096, (int)Math.Min(fs.Length, 4096))];
                int read = fs.Read(probe, 0, probe.Length);
                bool hasUtf16Bom = read >= 2 && ((probe[0] == 0xFF && probe[1] == 0xFE) || (probe[0] == 0xFE && probe[1] == 0xFF));
                if (!hasUtf16Bom)
                {
                    for (int i = 0; i < read; i++)
                    {
                        if (probe[i] == 0) return null;
                    }
                }
                fs.Position = 0;
                long length = fs.Length;
                long toRead = length;
                if (maxBytes > 0 && length > maxBytes)
                {
                    toRead = maxBytes;
                    truncated = true;
                }
                if (toRead > int.MaxValue - 64) toRead = int.MaxValue - 64;
                byte[] bytes = new byte[(int)toRead];
                int offset = 0;
                while (offset < bytes.Length)
                {
                    int n = fs.Read(bytes, offset, bytes.Length - offset);
                    if (n <= 0) break;
                    offset += n;
                }
                if (offset != bytes.Length) Array.Resize(ref bytes, offset);
                if (truncated)
                {
                    // 尽量截在换行处，避免把多字节字符切半导致严格 UTF-8 解码失败而误回退 GB18030
                    int cut = -1;
                    int lower = Math.Max(0, bytes.Length - 4096);
                    for (int i = bytes.Length - 1; i >= lower; i--)
                    {
                        if (bytes[i] == (byte)'\n') { cut = i + 1; break; }
                    }
                    if (cut > 0 && cut < bytes.Length) Array.Resize(ref bytes, cut);
                }
                // BOM → 严格 UTF-8 → GB18030 回退，避免 GBK 文本读成乱码
                TextEncodingHelper.TryDecode(bytes, out string text, out encoding, out hasBom);
                return text;
            }
        }

        private void ApplyRulesToLine(
            string line,
            int lineNumber,
            int lineStartOffset,
            string filePath,
            string relativePath,
            bool ignored,
            List<ScanFinding> sink)
        {
            for (int r = 0; r < _rules.Count; r++)
            {
                var rule = _rules[r];
                try
                {
                    foreach (Match match in rule.Pattern.Matches(line))
                    {
                        Group target = rule.ValueGroupIndex > 0 && rule.ValueGroupIndex < match.Groups.Count
                            ? match.Groups[rule.ValueGroupIndex]
                            : match.Groups[0];
                        if (!target.Success || target.Length == 0) continue;

                        string value = target.Value;
                        if (!PassesSemanticFilter(rule, line, target.Index, value)) continue;
                        if (IsAllowlisted(value)) continue;

                        string masked = ScanFinding.MaskValue(value, rule.Replacement);
                        sink.Add(new ScanFinding
                        {
                            FilePath = filePath,
                            RelativePath = relativePath,
                            Line = lineNumber,
                            Column = target.Index + 1,
                            StartOffset = lineStartOffset + target.Index,
                            Length = target.Length,
                            RuleId = rule.Id,
                            RuleGroup = rule.Group,
                            RuleName = rule.Name,
                            Severity = rule.Severity,
                            Replacement = rule.Replacement,
                            MatchedValue = value,
                            MaskedPreview = masked,
                            ContextSnippet = ScanFinding.BuildMaskedContext(line, target.Index, target.Length, masked),
                            Message = rule.Description,
                            SuggestedAction = rule.SuggestedAction,
                            IsIgnored = ignored,
                            ManualReviewRequired = rule.Replacement == ReplacementKind.ManualReview
                        });
                    }
                }
                catch (RegexMatchTimeoutException)
                {
                    sink.Add(new ScanFinding
                    {
                        FilePath = filePath,
                        RelativePath = relativePath,
                        Line = lineNumber,
                        Column = 1,
                        StartOffset = lineStartOffset,
                        Length = 0,
                        RuleId = "S-00-REGEX-TIMEOUT",
                        RuleGroup = "S-00",
                        RuleName = "正则匹配超时",
                        Severity = ScanSeverity.Warning,
                        Replacement = ReplacementKind.None,
                        MaskedPreview = string.Empty,
                        ContextSnippet = string.Empty,
                        Message = $"规则 {rule.Id} 在 {RegexTimeout.TotalSeconds:0} 秒内未完成匹配，已跳过本行；请检查自定义正则是否存在灾难性回溯。",
                        SuggestedAction = "简化自定义正则或拆分待扫描文件后重试。",
                        IsIgnored = ignored,
                        ManualReviewRequired = true
                    });
                    AuditLog.Warn($"规则 {rule.Id} 匹配超时，已跳过第 {lineNumber} 行");
                }
            }
        }

        private void ApplyHighEntropyToLine(
            string line,
            int lineNumber,
            int lineStartOffset,
            string filePath,
            string relativePath,
            bool ignored,
            List<ScanFinding> sink)
        {
            foreach (var hit in EntropyCheck.FindContextualHighEntropy(line, _options.EntropyThreshold))
            {
                if (IsAllowlisted(hit.Value)) continue;
                string masked = ScanFinding.MaskValue(hit.Value, ReplacementKind.Secret);
                sink.Add(new ScanFinding
                {
                    FilePath = filePath,
                    RelativePath = relativePath,
                    Line = lineNumber,
                    Column = hit.Index + 1,
                    StartOffset = lineStartOffset + hit.Index,
                    Length = hit.Length,
                    RuleId = "S-01-HIGH-ENTROPY",
                    RuleGroup = "S-01",
                    RuleName = "高熵敏感串（启发式）",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.Secret,
                    MatchedValue = hit.Value,
                    MaskedPreview = masked,
                    ContextSnippet = ScanFinding.BuildMaskedContext(line, hit.Index, hit.Length, masked),
                    Message = $"检测到凭据关键字附近的高熵字符串（Shannon 熵 {hit.Entropy:F2}）。",
                    SuggestedAction = "脱敏替换为 <REDACTED_SECRET_#N>，若为示例占位符可加 <!-- docforge-ignore -->。",
                    IsIgnored = ignored,
                    ManualReviewRequired = false
                });
            }
        }

        private static bool PassesSemanticFilter(SecretRule rule, string line, int colStart, string value)
        {
            if (rule.Id == "S-01-LABELED-SECRET")
            {
                if (EntropyCheck.IsPlaceholderOrBenign(value)) return false;
                if (SafeIsMatch(CjkRegex, value, false)) return false;
                // 避免匹配 C# 类型/方法/占位参数名（如 string password = param; 或 password: string）
                if (value.Length < 6) return false;
                if (value.StartsWith("http://", StringComparison.OrdinalIgnoreCase)
                    || value.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
                    return false;
                // 连接串中 Password= 由 S-02 专责保留结构替换
                if (SafeIsMatch(ConnectionContextRegex, line, false) &&
                    line.IndexOf("Password", StringComparison.OrdinalIgnoreCase) >= 0)
                    return false;
            }
            else if (rule.Id == "S-01-ADO-PAT")
            {
                if (EntropyCheck.IsPlaceholderOrBenign(value)) return false;
                if (EntropyCheck.ShannonEntropy(value) < 3.4) return false;
            }
            else if (rule.Id == "S-02-DB-CONNSTR")
            {
                if (!SafeIsMatch(ConnectionContextRegex, line, false)) return false;
                if (EntropyCheck.IsPlaceholderOrBenign(value)) return false;
            }
            else if (rule.Id == "S-02-SB-CONNSTR" || rule.Id == "S-02-STORAGE-CONNSTR")
            {
                if (EntropyCheck.IsPlaceholderOrBenign(value)) return false;
            }
            else if (rule.Id == "S-03-EMAIL")
            {
                int at = value.LastIndexOf('@');
                if (at <= 0 || at >= value.Length - 1) return false;
                string domain = value.Substring(at + 1);
                if (SafeEmailDomains.Contains(domain) || domain.EndsWith(".example", StringComparison.OrdinalIgnoreCase) || domain.EndsWith(".local", StringComparison.OrdinalIgnoreCase))
                    return false;
            }
            else if (rule.Id == "S-03-IDCARD-CN")
            {
                return IsValidChineseIdCard(value);
            }
            else if (rule.Id == "S-04-DYNAMICS-DOMAIN")
            {
                if (value.EndsWith(".example", StringComparison.OrdinalIgnoreCase)) return false;
            }
            else if (rule.Id == "S-04-PRIVATE-IP")
            {
                // 过滤版本号写法（如 v10.0.1.2）
                if (colStart > 0 && (line[colStart - 1] == 'v' || line[colStart - 1] == 'V'))
                    return false;
            }

            return true;
        }

        public static bool IsValidChineseIdCard(string id)
        {
            if (string.IsNullOrEmpty(id) || id.Length != 18) return false;
            int sum = 0;
            for (int i = 0; i < 17; i++)
            {
                char ch = id[i];
                if (ch < '0' || ch > '9') return false;
                sum += (ch - '0') * IdWeights[i];
            }
            char expected = IdCheckChars[sum % 11];
            return char.ToUpperInvariant(id[17]) == expected;
        }

        private bool IsAllowlisted(string value)
        {
            if (string.IsNullOrEmpty(value)) return false;
            if (_allowValues.Contains(value.Trim())) return true;
            for (int i = 0; i < _allowPatterns.Count; i++)
            {
                try
                {
                    if (_allowPatterns[i].IsMatch(value)) return true;
                }
                catch (RegexMatchTimeoutException)
                {
                    AuditLog.Warn("白名单正则匹配超时，已忽略该模式");
                }
            }
            return false;
        }

        private static bool SafeIsMatch(Regex regex, string input, bool fallback)
        {
            try { return regex.IsMatch(input); }
            catch (RegexMatchTimeoutException) { return fallback; }
        }

        private static List<ScanFinding> DeduplicateOverlaps(List<ScanFinding> lineFindings)
        {
            if (lineFindings.Count <= 1) return lineFindings;

            // 优先级高（数值小）> 阻断 > 跨度更精准（若同一位置 S-02 已覆盖则优先保留 S-02）
            var ordered = lineFindings
                .OrderBy(f => GetPriority(f.RuleId))
                .ThenByDescending(f => f.Severity)
                .ThenByDescending(f => f.Length)
                .ToList();

            var kept = new List<ScanFinding>();
            for (int i = 0; i < ordered.Count; i++)
            {
                var candidate = ordered[i];
                bool overlaps = false;
                int cStart = candidate.StartOffset;
                int cEnd = cStart + candidate.Length;

                for (int j = 0; j < kept.Count; j++)
                {
                    var k = kept[j];
                    int kStart = k.StartOffset;
                    int kEnd = kStart + k.Length;
                    if (cStart < kEnd && kStart < cEnd)
                    {
                        // 允许 S-05 禁用词与非禁用词并存? 不，如同一词被 S-04 与 S-05 命中，优先保留阻断级 S-05
                        overlaps = true;
                        break;
                    }
                }
                if (!overlaps) kept.Add(candidate);
            }

            return kept.OrderBy(f => f.Column).ToList();
        }

        private static int GetPriority(string ruleId)
        {
            if (ruleId.StartsWith("S-05", StringComparison.Ordinal)) return 10;
            if (ruleId.StartsWith("S-02", StringComparison.Ordinal)) return 20;
            if (ruleId == "S-01-PRIVATE-KEY") return 25;
            if (ruleId == "S-01-BEARER-JWT") return 26;
            if (ruleId == "S-01-JWT" || ruleId == "S-01-API-PREFIX" || ruleId == "S-01-AZURE-STORAGE-KEY") return 30;
            if (ruleId == "S-01-LABELED-SECRET" || ruleId == "S-01-ADO-PAT") return 40;
            if (ruleId == "S-01-HIGH-ENTROPY") return 55;
            if (ruleId.StartsWith("S-03", StringComparison.Ordinal)) return 60;
            if (ruleId.StartsWith("S-04", StringComparison.Ordinal)) return 70;
            return 80;
        }

        private static List<SecretRule> BuildRules(ScanOptions options)
        {
            ScanSeverity piiSeverity = options.EscalatePiiToBlock ? ScanSeverity.Block : ScanSeverity.Warning;
            var rules = new List<SecretRule>
            {
                // ── S-01 密钥与令牌（阻断） ──
                new SecretRule
                {
                    Id = "S-01-PRIVATE-KEY",
                    Group = "S-01",
                    Name = "私钥头",
                    Description = "检测到 PEM 私钥头部标识，严禁外发。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.Secret,
                    ValueGroupIndex = 0,
                    Pattern = CreateRegex(@"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", RegexOptions.Compiled),
                    SuggestedAction = "立即移除私钥并轮换对应凭据。"
                },
                new SecretRule
                {
                    Id = "S-01-BEARER-JWT",
                    Group = "S-01",
                    Name = "Bearer / JWT 令牌",
                    Description = "检测到 HTTP Bearer 认证令牌。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.Secret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?i)\bBearer\s+([A-Za-z0-9\-_=]{12,}(?:\.[A-Za-z0-9\-_=]+)*)", RegexOptions.Compiled),
                    SuggestedAction = "替换为 <REDACTED_SECRET_#N>。"
                },
                new SecretRule
                {
                    Id = "S-01-JWT",
                    Group = "S-01",
                    Name = "JWT 令牌",
                    Description = "检测到三段式 JWT 令牌。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.Secret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?<![A-Za-z0-9\-_])(eyJ[A-Za-z0-9\-_]{8,}\.eyJ[A-Za-z0-9\-_]{8,}\.[A-Za-z0-9\-_]{8,})(?![A-Za-z0-9\-_])", RegexOptions.Compiled),
                    SuggestedAction = "替换为 <REDACTED_SECRET_#N>。"
                },
                new SecretRule
                {
                    Id = "S-01-API-PREFIX",
                    Group = "S-01",
                    Name = "云平台/AI API 令牌",
                    Description = "检测到常见厂商前缀的 API Token / Key。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.Secret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?<![A-Za-z0-9_\-])(sk-ant-[A-Za-z0-9\-_]{16,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9\-]{10,})(?![A-Za-z0-9_\-])", RegexOptions.Compiled),
                    SuggestedAction = "替换为 <REDACTED_SECRET_#N> 并确认是否需轮换密钥。"
                },
                new SecretRule
                {
                    Id = "S-01-AZURE-STORAGE-KEY",
                    Group = "S-01",
                    Name = "Azure Storage Key",
                    Description = "检测到 88 位 Base64 Azure Storage 访问密钥特征。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.Secret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?<![A-Za-z0-9+/=])([A-Za-z0-9+/]{86}==)(?![A-Za-z0-9+/=])", RegexOptions.Compiled),
                    SuggestedAction = "替换为 <REDACTED_SECRET_#N>。"
                },
                new SecretRule
                {
                    Id = "S-01-ADO-PAT",
                    Group = "S-01",
                    Name = "ADO PAT 个人访问令牌",
                    Description = "检测到 52 位 Base32 Azure DevOps PAT 特征。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.Secret,
                    ValueGroupIndex = 1,
                    // ADO PAT 常见为大写字母+数字（Base32 2-7），大小写不敏感并依赖熵过滤平衡误报
                    Pattern = CreateRegex(@"(?<![A-Za-z0-9+/=_\-])([A-Za-z2-7]{52})(?![A-Za-z0-9+/=_\-])", RegexOptions.Compiled),
                    SuggestedAction = "替换为 <REDACTED_SECRET_#N> 并撤销已暴露的 PAT。"
                },
                new SecretRule
                {
                    Id = "S-01-LABELED-SECRET",
                    Group = "S-01",
                    Name = "密钥/凭据字段",
                    Description = "检测到显式命名的密钥、密码或令牌赋值。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.Secret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(
                        @"(?i)(?:client[_-]?secret|anthropic_auth_token|openai_api_key|azure_devops_ext_pat|personal[_-]?access[_-]?token|ado[_-]?pat|api[_-]?key|x-api-key|access[_-]?token|auth[_-]?token|refresh[_-]?token|secret[_-]?key|private[_-]?key|storage[_-]?account[_-]?key|shared[_-]?access[_-]?signature|sas[_-]?token|app[_-]?secret|signing[_-]?key|\bpat\b|\bpassword\b|\bpasswd\b)\s*[""']?\s*(?:[:=]|=>)\s*(?:[""']([^""'\r\n]{6,})[""']|([^\s;,)}\]""'\r\n]{6,}))",
                        RegexOptions.Compiled),
                    SuggestedAction = "替换为 <REDACTED_SECRET_#N>（不保留前后缀）。"
                },

                // ── S-02 连接字符串（阻断，保留键名与协议结构） ──
                new SecretRule
                {
                    Id = "S-02-SB-CONNSTR",
                    Group = "S-02",
                    Name = "Service Bus / Event Hub 连接串密钥",
                    Description = "检测到连接字符串中的 SharedAccessKey 凭据。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.ConnectionStringSecret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?i)\bSharedAccessKey\s*=\s*([^;\s""'<>\r\n]{10,})", RegexOptions.Compiled),
                    SuggestedAction = "保留 Endpoint 与键名结构，仅替换 SharedAccessKey 值。"
                },
                new SecretRule
                {
                    Id = "S-02-STORAGE-CONNSTR",
                    Group = "S-02",
                    Name = "Azure Storage 连接串密钥",
                    Description = "检测到连接字符串中的 AccountKey 凭据。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.ConnectionStringSecret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?i)\bAccountKey\s*=\s*([A-Za-z0-9+/=]{16,})", RegexOptions.Compiled),
                    SuggestedAction = "保留协议与 AccountName 结构，仅替换 AccountKey 值。"
                },
                new SecretRule
                {
                    Id = "S-02-DB-CONNSTR",
                    Group = "S-02",
                    Name = "数据库连接串密码",
                    Description = "检测到数据库连接字符串中的 Password/Pwd 凭据。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.ConnectionStringSecret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?i)\b(?:Password|Pwd)\s*=\s*([^;\s""'<>\r\n]{4,})", RegexOptions.Compiled),
                    SuggestedAction = "保留 Server/Database 键名结构，仅替换密码值。"
                },
                new SecretRule
                {
                    Id = "S-02-URL-CREDS",
                    Group = "S-02",
                    Name = "URL 内嵌凭据",
                    Description = "检测到包含用户名与密码的 URL。",
                    Severity = ScanSeverity.Block,
                    Replacement = ReplacementKind.ConnectionStringSecret,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?i)\bhttps?://([^/\s""'<>@]+:[^/\s""'<>@]+)@[^\s""'<>]+", RegexOptions.Compiled),
                    SuggestedAction = "保留协议与主机名，仅替换内嵌凭据段。"
                },

                // ── S-03 个人标识（默认警告，外发可升阻断） ──
                new SecretRule
                {
                    Id = "S-03-EMAIL",
                    Group = "S-03",
                    Name = "邮箱地址",
                    Description = "检测到真实邮箱地址。",
                    Severity = piiSeverity,
                    Replacement = ReplacementKind.Email,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?<![A-Za-z0-9._%+\-])([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})(?![A-Za-z0-9.\-])", RegexOptions.Compiled),
                    SuggestedAction = "一致映射为 user_01@example.com。"
                },
                new SecretRule
                {
                    Id = "S-03-PHONE-CN",
                    Group = "S-03",
                    Name = "中国大陆手机号",
                    Description = "检测到 11 位中国大陆手机号。",
                    Severity = piiSeverity,
                    Replacement = ReplacementKind.Phone,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?<!\d)(1[3-9]\d{9})(?!\d)", RegexOptions.Compiled),
                    SuggestedAction = "一致映射为 138****0001。"
                },
                new SecretRule
                {
                    Id = "S-03-IDCARD-CN",
                    Group = "S-03",
                    Name = "身份证号",
                    Description = "检测到通过校验位的 18 位中国居民身份证号。",
                    Severity = piiSeverity,
                    Replacement = ReplacementKind.IdCard,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?<!\d)([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?!\d)", RegexOptions.Compiled),
                    SuggestedAction = "一致映射为 ID_REDACTED_01。"
                },

                // ── S-04 环境与内网地址（警告） ──
                new SecretRule
                {
                    Id = "S-04-DYNAMICS-DOMAIN",
                    Group = "S-04",
                    Name = "Dynamics 365 组织域名",
                    Description = "检测到真实的 Dynamics / Dataverse 环境域名。",
                    Severity = ScanSeverity.Warning,
                    Replacement = ReplacementKind.DynamicsDomain,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?<![A-Za-z0-9\-])([a-zA-Z0-9][a-zA-Z0-9\-]*(?:\.[a-zA-Z0-9\-]+)*\.(?:crm\d*\.dynamics\.(?:cn|com)|dynamics\.(?:cn|com)))(?![A-Za-z0-9\-])", RegexOptions.Compiled),
                    SuggestedAction = "一致映射为 org-demo-01.crm.example。"
                },
                new SecretRule
                {
                    Id = "S-04-PRIVATE-IP",
                    Group = "S-04",
                    Name = "私网 IP 地址",
                    Description = "检测到内网私有 IPv4 地址。",
                    Severity = ScanSeverity.Warning,
                    Replacement = ReplacementKind.PrivateIp,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"(?<![\d.])((?:10\.(?:25[0-5]|2[0-4]\d|1?\d?\d)|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d))(?![\d.])", RegexOptions.Compiled),
                    SuggestedAction = "一致映射为 10.0.0.1。"
                },
                new SecretRule
                {
                    Id = "S-04-LOCAL-USER-PATH",
                    Group = "S-04",
                    Name = "本机用户绝对路径",
                    Description = "检测到包含个人用户名的本机绝对路径。",
                    Severity = ScanSeverity.Warning,
                    Replacement = ReplacementKind.LocalUserPath,
                    ValueGroupIndex = 1,
                    Pattern = CreateRegex(@"([A-Za-z]:(?:\\\\|\\|/)Users(?:\\\\|\\|/)[^\\/:*?""<>|\r\n'""`]+)", RegexOptions.Compiled | RegexOptions.IgnoreCase),
                    SuggestedAction = "替换为 C:\\Work。"
                }
            };

            // 修复 S-01-LABELED-SECRET：支持引号内组 1 或无引号组 2
            var labeledIdx = rules.FindIndex(r => r.Id == "S-01-LABELED-SECRET");
            if (labeledIdx >= 0)
            {
                // 改用单一捕获组，避免 ValueGroupIndex=1 漏掉无引号赋值
                rules[labeledIdx].Pattern = CreateRegex(
                    @"(?i)(?:client[_-]?secret|anthropic_auth_token|openai_api_key|azure_devops_ext_pat|personal[_-]?access[_-]?token|ado[_-]?pat|api[_-]?key|x-api-key|access[_-]?token|auth[_-]?token|refresh[_-]?token|secret[_-]?key|private[_-]?key|storage[_-]?account[_-]?key|shared[_-]?access[_-]?signature|sas[_-]?token|app[_-]?secret|signing[_-]?key|\bpat\b|\bpassword\b|\bpasswd\b)\s*[""']?\s*(?:[:=]|=>)\s*[""']?([^\s;,)}\]""'<>\r\n]{6,})",
                    RegexOptions.Compiled);
                rules[labeledIdx].ValueGroupIndex = 1;
            }

            // ── S-05 跨客户防串名与自定义禁用词（阻断，强制人工核对） ──
            var custom = options.CustomRules ?? new CustomRulesConfig();
            string activeId = (options.TargetCustomerProfile ?? string.Empty).Trim();

            if (!string.IsNullOrEmpty(activeId) && custom.CustomerProfiles != null)
            {
                foreach (var profile in custom.CustomerProfiles)
                {
                    if (profile == null) continue;
                    bool isActive = string.Equals(profile.Id, activeId, StringComparison.OrdinalIgnoreCase)
                        || string.Equals(profile.Name, activeId, StringComparison.OrdinalIgnoreCase)
                        || (profile.Aliases != null && profile.Aliases.Any(a => string.Equals(a, activeId, StringComparison.OrdinalIgnoreCase)));
                    if (isActive) continue;

                    var terms = new List<string>();
                    if (!string.IsNullOrWhiteSpace(profile.Name)) terms.Add(profile.Name);
                    if (profile.Aliases != null) terms.AddRange(profile.Aliases);
                    if (profile.Domains != null) terms.AddRange(profile.Domains);
                    if (profile.Keywords != null) terms.AddRange(profile.Keywords);

                    foreach (var term in terms.Where(t => !string.IsNullOrWhiteSpace(t)).Distinct(StringComparer.OrdinalIgnoreCase))
                    {
                        rules.Add(CreateTermRule(
                            id: "S-05-CROSS-CUSTOMER-" + SanitizeRuleId(profile.Id.Length > 0 ? profile.Id : profile.Name),
                            name: "跨客户防串名：" + profile.DisplayName,
                            description: $"当前目标客户为 [{activeId}]，文档中残留其他客户 [{profile.DisplayName}] 标识。",
                            term: term.Trim(),
                            suggestedAction: "人工核对并清除其他客户名称或域名，防止串客户泄密。"));
                    }
                }
            }

            var denyTerms = new List<string>();
            if (custom.BlockedTerms != null) denyTerms.AddRange(custom.BlockedTerms);
            if (options.ExtraDenyTerms != null) denyTerms.AddRange(options.ExtraDenyTerms);

            foreach (var term in denyTerms.Where(t => !string.IsNullOrWhiteSpace(t)).Distinct(StringComparer.OrdinalIgnoreCase))
            {
                rules.Add(CreateTermRule(
                    id: "S-05-DENY-TERM",
                    name: "自定义禁用词",
                    description: "命中项目配置禁用词（防串客户/未公开代号）。",
                    term: term.Trim(),
                    suggestedAction: "人工核对上下文并替换或删除该敏感词。"));
            }

            if (custom.ExtraRegexRules != null)
            {
                foreach (var extra in custom.ExtraRegexRules)
                {
                    if (extra == null || string.IsNullOrWhiteSpace(extra.Pattern)) continue;
                    try
                    {
                        var sev = string.Equals(extra.Severity, "Warning", StringComparison.OrdinalIgnoreCase)
                            ? ScanSeverity.Warning
                            : ScanSeverity.Block;
                        rules.Add(new SecretRule
                        {
                            Id = string.IsNullOrWhiteSpace(extra.Id) ? "S-05-CUSTOM-REGEX" : extra.Id.Trim(),
                            Group = "S-05",
                            Name = string.IsNullOrWhiteSpace(extra.Name) ? "自定义正则规则" : extra.Name.Trim(),
                            Description = string.IsNullOrWhiteSpace(extra.Description) ? "命中用户自定义扫描规则。" : extra.Description.Trim(),
                            Severity = sev,
                            Replacement = ReplacementKind.ManualReview,
                            ValueGroupIndex = 0,
                            Pattern = new Regex(extra.Pattern, RegexOptions.Compiled | RegexOptions.IgnoreCase, RegexTimeout),
                            SuggestedAction = "按项目规则人工核对并处理。"
                        });
                    }
                    catch (ArgumentException)
                    {
                        AuditLog.Warn("忽略无效的自定义正则规则: " + extra.Id);
                    }
                }
            }

            return rules;
        }

        private static SecretRule CreateTermRule(string id, string name, string description, string term, string suggestedAction)
        {
            string escaped = Regex.Escape(term);
            bool asciiWord = term.All(ch => ch < 128 && (char.IsLetterOrDigit(ch) || ch == '_' || ch == '-'));
            string pattern = asciiWord
                ? $@"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])"
                : escaped;

            return new SecretRule
            {
                Id = id,
                Group = "S-05",
                Name = name,
                Description = description,
                Severity = ScanSeverity.Block,
                Replacement = ReplacementKind.ManualReview,
                ValueGroupIndex = 0,
                Pattern = CreateRegex(pattern, RegexOptions.Compiled | RegexOptions.IgnoreCase),
                SuggestedAction = suggestedAction
            };
        }

        private static string SanitizeRuleId(string raw)
        {
            var sb = new StringBuilder();
            foreach (char ch in raw ?? string.Empty)
            {
                if (char.IsLetterOrDigit(ch) || ch == '-' || ch == '_') sb.Append(char.ToUpperInvariant(ch));
            }
            return sb.Length > 0 ? sb.ToString() : "OTHER";
        }

        private static bool IsStandaloneIgnoreLine(string line)
        {
            try
            {
                string stripped = IgnoreMarker.Replace(line, string.Empty).Trim();
                return stripped.Length == 0;
            }
            catch (RegexMatchTimeoutException)
            {
                return false;
            }
        }

        private static List<(int LineNumber, int StartOffset, string Text)> SplitLinesWithOffsets(string text)
        {
            var list = new List<(int, int, string)>();
            int lineNo = 1;
            int pos = 0;
            while (pos <= text.Length)
            {
                int lf = text.IndexOf('\n', pos);
                if (lf < 0)
                {
                    string tail = text.Substring(pos);
                    if (tail.EndsWith("\r", StringComparison.Ordinal))
                        tail = tail.Substring(0, tail.Length - 1);
                    list.Add((lineNo, pos, tail));
                    break;
                }

                int len = lf - pos;
                if (len > 0 && text[lf - 1] == '\r') len--;
                list.Add((lineNo, pos, text.Substring(pos, len)));
                pos = lf + 1;
                lineNo++;
            }
            return list;
        }
    }
}
