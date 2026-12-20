using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;

namespace DocForge.Core.Pdf
{
    public enum PdfExportMethod
    {
        Auto,
        WordCom,
        EdgeHeadless
    }

    public sealed class PdfExportOptions
    {
        public PdfExportMethod Method { get; set; } = PdfExportMethod.Auto;
        /// <summary>.docx 转 PDF 时，Word COM 不可用则用该配套 HTML 经 Edge 无头打印兜底。</summary>
        public string CompanionHtmlPath { get; set; } = string.Empty;
        public string EdgeExecutablePath { get; set; } = string.Empty;
        public int TimeoutSeconds { get; set; } = 90;
    }

    public sealed class PdfExportResult
    {
        public bool Success { get; set; }
        public string OutputPath { get; set; } = string.Empty;
        /// <summary>实际采用的方式：word / edge / 空。</summary>
        public string Method { get; set; } = string.Empty;
        public string MethodLabel => Method == "word" ? "Microsoft Word（COM）" : (Method == "edge" ? "Microsoft Edge（无头打印）" : string.Empty);
        public string Message { get; set; } = string.Empty;
        public List<string> Warnings { get; set; } = new List<string>();
    }

    /// <summary>
    /// F-09 PDF 交付导出：把 .docx（优先本机 Word COM，无 Word 时可用配套 HTML 经 Edge 无头打印）
    /// 或 .html/.htm 导出为不可编辑的 PDF 副本。只读打开源文件，写临时文件成功后再原子替换目标路径。
    /// </summary>
    public static class PdfExporter
    {
        private const int WdExportFormatPdf = 17;

        public static PdfExportResult Export(string inputPath, string outputPdfPath, PdfExportOptions options = null)
        {
            PdfExportResult result = ExportCore(inputPath, outputPdfPath, options);
            try
            {
                DocForge.Core.Config.AuditLog.RecordAction(
                    "PDF",
                    $"success={result.Success}, method={result.Method}, in={Path.GetFileName(inputPath ?? string.Empty)}, out={Path.GetFileName(outputPdfPath ?? string.Empty)}, msg={result.Message}");
            }
            catch { }
            return result;
        }

        private static PdfExportResult ExportCore(string inputPath, string outputPdfPath, PdfExportOptions options = null)
        {
            var opt = options ?? new PdfExportOptions();
            var result = new PdfExportResult { OutputPath = outputPdfPath ?? string.Empty };

            if (string.IsNullOrWhiteSpace(inputPath))
                return Fail(result, "请指定要导出 PDF 的 .docx 或 .html 文件。");
            if (string.IsNullOrWhiteSpace(outputPdfPath))
                return Fail(result, "请指定输出 PDF 路径。");

            string inputFull = Path.GetFullPath(inputPath);
            if (!File.Exists(inputFull))
                return Fail(result, "找不到输入文件：" + inputFull);

            string outputFull = Path.GetFullPath(outputPdfPath);
            if (!outputFull.EndsWith(".pdf", StringComparison.OrdinalIgnoreCase))
                return Fail(result, "输出路径必须以 .pdf 结尾：" + outputFull);

            string inExt = Path.GetExtension(inputFull).ToLowerInvariant();
            bool inputIsDocx = inExt == ".docx" || inExt == ".docm";
            bool inputIsHtml = inExt == ".html" || inExt == ".htm";
            if (!inputIsDocx && !inputIsHtml)
                return Fail(result, "PDF 导出仅支持 .docx（Word COM / 配套 HTML 兜底）或 .html/.htm（Edge 无头打印）。当前输入：" + inExt);

            if (opt.Method == PdfExportMethod.WordCom && !inputIsDocx)
                return Fail(result, "Word COM 模式仅支持 .docx 输入；.html 请使用 auto 或 edge 模式。");

            string outDir = Path.GetDirectoryName(outputFull);
            if (!string.IsNullOrEmpty(outDir)) Directory.CreateDirectory(outDir);

            string tempPdf = outputFull + "." + Guid.NewGuid().ToString("N") + ".tmp.pdf";
            string lastError = string.Empty;

            try
            {
                bool allowWord = opt.Method == PdfExportMethod.Auto || opt.Method == PdfExportMethod.WordCom;
                bool allowEdge = opt.Method == PdfExportMethod.Auto || opt.Method == PdfExportMethod.EdgeHeadless;

                if (inputIsDocx && allowWord)
                {
                    if (TryExportWithWord(inputFull, tempPdf, out string wordError))
                    {
                        CommitPdf(tempPdf, outputFull);
                        result.Success = true;
                        result.Method = "word";
                        result.Message = "已通过 Microsoft Word（COM，只读打开）导出 PDF。";
                        return result;
                    }
                    lastError = wordError;
                    result.Warnings.Add(wordError);
                }

                if (allowEdge)
                {
                    string htmlPath = inputIsHtml ? inputFull : opt.CompanionHtmlPath;
                    if (!string.IsNullOrWhiteSpace(htmlPath) && File.Exists(htmlPath))
                    {
                        if (TryExportWithEdge(Path.GetFullPath(htmlPath), tempPdf, opt, out string edgeError))
                        {
                            CommitPdf(tempPdf, outputFull);
                            result.Success = true;
                            result.Method = "edge";
                            result.Message = "已通过 Microsoft Edge（无头打印）导出 PDF。";
                            return result;
                        }
                        lastError = edgeError;
                        result.Warnings.Add(edgeError);
                    }
                    else if (inputIsDocx)
                    {
                        string hint = "未提供可用的配套 HTML，无法用 Edge 无头转换 .docx（可在 build 时加 --html，或用 pdf --html <文件> 指定）。";
                        lastError = lastError.Length > 0 ? lastError + "；" + hint : hint;
                        result.Warnings.Add(hint);
                    }
                }

                if (string.IsNullOrEmpty(lastError))
                    lastError = "已禁用可用的 PDF 导出方式（请检查 --method 参数）。";
                result.Success = false;
                result.Message = "PDF 导出失败：" + lastError;
                return result;
            }
            catch (Exception ex)
            {
                result.Success = false;
                result.Message = "PDF 导出失败：" + ex.Message;
                return result;
            }
            finally
            {
                try { if (File.Exists(tempPdf)) File.Delete(tempPdf); } catch { }
            }
        }

        private static PdfExportResult Fail(PdfExportResult result, string message)
        {
            result.Success = false;
            result.Message = message;
            return result;
        }

        private static void CommitPdf(string tempPdf, string outputFull)
        {
            if (!File.Exists(tempPdf) || new FileInfo(tempPdf).Length == 0)
                throw new IOException("PDF 生成后输出文件为空或不存在。");
            File.Move(tempPdf, outputFull, true);
        }

        // ---------------- Word COM ----------------

        private static bool TryExportWithWord(string inputDocx, string outputPdfTmp, out string error)
        {
            error = string.Empty;
            if (!OperatingSystem.IsWindows())
            {
                error = "当前系统不是 Windows，无法使用 Microsoft Word COM。";
                return false;
            }

            Type wordType;
            try
            {
                wordType = Type.GetTypeFromProgID("Word.Application");
            }
            catch (Exception ex)
            {
                error = "检测 Word COM 失败：" + ex.Message;
                return false;
            }
            if (wordType == null)
            {
                error = "未检测到本机 Microsoft Word（COM 未注册）。";
                return false;
            }

            object app = null;
            object docs = null;
            object doc = null;
            try
            {
                app = Activator.CreateInstance(wordType);
                if (app == null)
                {
                    error = "无法创建 Word COM 实例。";
                    return false;
                }
                wordType.InvokeMember("Visible", BindingFlags.SetProperty, null, app, new object[] { false });
                wordType.InvokeMember("DisplayAlerts", BindingFlags.SetProperty, null, app, new object[] { 0 });

                docs = wordType.InvokeMember("Documents", BindingFlags.GetProperty, null, app, null);
                Type docsType = docs.GetType();
                // Open(FileName, ConfirmConversions=false, ReadOnly=true, AddToRecentFiles=false)
                doc = docsType.InvokeMember("Open", BindingFlags.InvokeMethod, null, docs,
                    new object[] { inputDocx, false, true, false });
                Type docType = doc.GetType();
                // ExportAsFixedFormat(OutputFileName, ExportFormat=17, OpenAfterExport, OptimizeFor, Range, From, To,
                //                     Item, IncludeDocProps, KeepIRM, CreateBookmarks, DocStructureTags,
                //                     BitmapMissingFonts, UseISO19005_1, FixedFormatExtClassPtr)
                docType.InvokeMember("ExportAsFixedFormat", BindingFlags.InvokeMethod, null, doc, new object[]
                {
                    outputPdfTmp, WdExportFormatPdf, false, 0, 0, 0, 0, 0, true, true, 0, true, true, false, Type.Missing
                });

                if (!File.Exists(outputPdfTmp) || new FileInfo(outputPdfTmp).Length == 0)
                {
                    error = "Word 导出后未生成 PDF 文件（可能文档受保护或格式损坏）。";
                    return false;
                }
                return true;
            }
            catch (Exception ex)
            {
                Exception inner = ex is TargetInvocationException tie && tie.InnerException != null ? tie.InnerException : ex;
                error = "Word COM 导出失败：" + inner.Message;
                return false;
            }
            finally
            {
                SafeComInvoke(doc, "Close", new object[] { 0 });
                ReleaseCom(doc);
                ReleaseCom(docs);
                SafeComInvoke(app, "Quit", new object[] { 0 });
                ReleaseCom(app);
            }
        }

        private static void SafeComInvoke(object comObject, string method, object[] args)
        {
            if (comObject == null) return;
            try { comObject.GetType().InvokeMember(method, BindingFlags.InvokeMethod, null, comObject, args); } catch { }
        }

        private static void ReleaseCom(object comObject)
        {
            if (comObject == null) return;
            try
            {
                if (OperatingSystem.IsWindows() && Marshal.IsComObject(comObject))
                    Marshal.FinalReleaseComObject(comObject);
            }
            catch { }
        }

        // ---------------- Edge 无头打印 ----------------

        public static string FindEdgeExecutable(string configuredPath = null)
        {
            if (!string.IsNullOrWhiteSpace(configuredPath) && File.Exists(configuredPath))
                return Path.GetFullPath(configuredPath);

            var candidates = new List<string>();
            string pf86 = Environment.GetEnvironmentVariable("ProgramFiles(x86)");
            string pf = Environment.GetEnvironmentVariable("ProgramFiles");
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            foreach (string root in new[] { pf86, pf, local })
            {
                if (string.IsNullOrWhiteSpace(root)) continue;
                candidates.Add(Path.Combine(root, "Microsoft", "Edge", "Application", "msedge.exe"));
            }
            foreach (string c in candidates)
            {
                try { if (File.Exists(c)) return c; } catch { }
            }
            return null;
        }

        private static bool TryExportWithEdge(string htmlFullPath, string outputPdfTmp, PdfExportOptions opt, out string error)
        {
            error = string.Empty;
            if (!File.Exists(htmlFullPath))
            {
                error = "找不到用于 Edge 打印的 HTML 文件：" + htmlFullPath;
                return false;
            }
            if (!OperatingSystem.IsWindows())
            {
                error = "当前系统不是 Windows，无法使用 Microsoft Edge 无头打印。";
                return false;
            }

            string edge = FindEdgeExecutable(opt.EdgeExecutablePath);
            if (string.IsNullOrEmpty(edge))
            {
                error = "未找到 Microsoft Edge（msedge.exe）；可安装 Edge 或用 --edge 指定可执行文件路径。";
                return false;
            }

            string profileDir = Path.Combine(Path.GetTempPath(), "DocForgePdf_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(profileDir);
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = edge,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = System.Text.Encoding.UTF8,
                    StandardErrorEncoding = System.Text.Encoding.UTF8
                };
                psi.ArgumentList.Add("--headless");
                psi.ArgumentList.Add("--disable-gpu");
                psi.ArgumentList.Add("--no-first-run");
                psi.ArgumentList.Add("--no-default-browser-check");
                psi.ArgumentList.Add("--disable-extensions");
                psi.ArgumentList.Add("--no-pdf-header-footer");
                psi.ArgumentList.Add("--user-data-dir=" + profileDir);
                psi.ArgumentList.Add("--print-to-pdf=" + Path.GetFullPath(outputPdfTmp));
                psi.ArgumentList.Add(new Uri(htmlFullPath).AbsoluteUri);

                int timeoutMs = Math.Max(5, opt.TimeoutSeconds <= 0 ? 90 : opt.TimeoutSeconds) * 1000;
                using (var proc = new Process { StartInfo = psi })
                {
                    var stdout = new System.Text.StringBuilder();
                    var stderr = new System.Text.StringBuilder();
                    proc.OutputDataReceived += (_, e) => { if (e.Data != null && stdout.Length < 4000) stdout.AppendLine(e.Data); };
                    proc.ErrorDataReceived += (_, e) => { if (e.Data != null && stderr.Length < 4000) stderr.AppendLine(e.Data); };
                    if (!proc.Start())
                    {
                        error = "无法启动 Microsoft Edge。";
                        return false;
                    }
                    proc.BeginOutputReadLine();
                    proc.BeginErrorReadLine();
                    if (!proc.WaitForExit(timeoutMs))
                    {
                        try { proc.Kill(entireProcessTree: true); } catch { }
                        error = $"Microsoft Edge 无头打印超时（{timeoutMs / 1000} 秒）。";
                        return false;
                    }
                    try { proc.WaitForExit(); } catch { }

                    if (proc.ExitCode != 0)
                    {
                        string detail = (stderr.ToString() + "\n" + stdout.ToString()).Trim();
                        if (detail.Length > 400) detail = detail.Substring(0, 400);
                        error = $"Microsoft Edge 无头打印失败（退出码 {proc.ExitCode}）：{detail}";
                        return false;
                    }
                    if (!File.Exists(outputPdfTmp) || new FileInfo(outputPdfTmp).Length == 0)
                    {
                        string detail = stderr.ToString().Trim();
                        if (detail.Length > 300) detail = detail.Substring(0, 300);
                        error = "Microsoft Edge 无头打印完成但未生成 PDF 文件。" + (detail.Length > 0 ? " " + detail : string.Empty);
                        return false;
                    }
                    return true;
                }
            }
            catch (Exception ex)
            {
                error = "Microsoft Edge 无头打印异常：" + ex.Message;
                return false;
            }
            finally
            {
                try { Directory.Delete(profileDir, true); } catch { }
            }
        }
    }
}
