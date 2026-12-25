using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace MdViewer.Core.Importers
{
    public sealed class ImportResult
    {
        public bool Success { get; set; }
        public string Markdown { get; set; } = string.Empty;
        public string SuggestedFileName { get; set; } = string.Empty;
        public string EngineName { get; set; } = string.Empty;
        public string SourcePath { get; set; } = string.Empty;
        public List<string> Warnings { get; set; } = new List<string>();
        public string Error { get; set; } = string.Empty;

        public static ImportResult Fail(string sourcePath, string engine, string error)
        {
            return new ImportResult
            {
                Success = false,
                SourcePath = sourcePath ?? string.Empty,
                SuggestedFileName = SuggestMdName(sourcePath),
                EngineName = engine ?? "builtin",
                Error = error ?? "转换失败"
            };
        }

        public static string SuggestMdName(string sourcePath)
        {
            if (string.IsNullOrWhiteSpace(sourcePath)) return "imported.md";
            string stem = Path.GetFileNameWithoutExtension(sourcePath);
            if (string.IsNullOrWhiteSpace(stem)) stem = "imported";
            return stem + ".md";
        }
    }

    /// <summary>
    /// 万能文档导入转 Markdown 统一调度器：
    /// 优先纯 C# 零依赖离线转换器（.docx / .xlsx / .pptx / .html / .csv / .tsv / .json / .xml），
    /// 对 .pdf 可选调用本机已安装的 markitdown CLI（绝不自动联网下载）。
    /// </summary>
    public static class DocumentImporter
    {
        public const long MaxInputFileBytes = 50L * 1024 * 1024;

        public static readonly string[] SupportedExtensions =
        {
            ".docx", ".xlsx", ".pptx", ".html", ".htm", ".csv", ".tsv", ".json", ".xml", ".pdf"
        };

        private static readonly HashSet<string> SupportedSet =
            new HashSet<string>(SupportedExtensions, StringComparer.OrdinalIgnoreCase);

        public static bool IsSupported(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return false;
            string ext = Path.GetExtension(path);
            return !string.IsNullOrEmpty(ext) && SupportedSet.Contains(ext);
        }

        public static Task<ImportResult> ConvertAsync(
            string inputPath,
            string markItDownPath = null,
            CancellationToken ct = default)
        {
            return Task.Run(() => Convert(inputPath, markItDownPath, ct), ct);
        }

        public static ImportResult Convert(
            string inputPath,
            string markItDownPath = null,
            CancellationToken ct = default)
        {
            if (string.IsNullOrWhiteSpace(inputPath))
                return ImportResult.Fail(inputPath, "builtin", "输入文件路径不能为空。");

            string fullPath;
            try { fullPath = Path.GetFullPath(inputPath.Trim().Trim('"')); }
            catch (Exception ex) { return ImportResult.Fail(inputPath, "builtin", "文件路径不合法：" + ex.Message); }

            if (!File.Exists(fullPath))
                return ImportResult.Fail(fullPath, "builtin", "找不到源文件：" + fullPath);

            FileInfo info;
            try
            {
                info = new FileInfo(fullPath);
                if (info.Length > MaxInputFileBytes)
                {
                    return ImportResult.Fail(fullPath, "builtin",
                        string.Format("文件超过单文件大小上限（{0:0.1} MB > 50 MB），为避免内存溢出已拦截。",
                            info.Length / (1024.0 * 1024.0)));
                }
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(fullPath, "builtin", "无法读取文件信息：" + ex.Message);
            }

            ct.ThrowIfCancellationRequested();
            string ext = Path.GetExtension(fullPath).ToLowerInvariant();

            switch (ext)
            {
                case ".docx":
                    return DocxToMarkdownConverter.ConvertFile(fullPath);
                case ".xlsx":
                    return XlsxToMarkdownConverter.ConvertFile(fullPath);
                case ".pptx":
                    return PptxToMarkdownConverter.ConvertFile(fullPath);
                case ".html":
                case ".htm":
                    return HtmlToMarkdownConverter.ConvertFile(fullPath);
                case ".csv":
                    return TabularToMarkdownConverter.ConvertDelimitedFile(fullPath, ',');
                case ".tsv":
                    return TabularToMarkdownConverter.ConvertDelimitedFile(fullPath, '\t');
                case ".json":
                    return TabularToMarkdownConverter.ConvertJsonFile(fullPath);
                case ".xml":
                    return TabularToMarkdownConverter.ConvertXmlFile(fullPath);
                case ".pdf":
                    return MarkItDownBridge.ConvertFile(fullPath, markItDownPath, ct);
                default:
                    return ImportResult.Fail(fullPath, "builtin", "暂不支持导入该文件格式：" + ext);
            }
        }
    }
}
