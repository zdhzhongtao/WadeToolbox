using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;

namespace MdViewer.Core.Importers
{
    /// <summary>
    /// 可选本机 markitdown CLI 桥接：
    /// 仅做本机 PATH 或用户指定路径检测与安全调用（ProcessStartInfo.ArgumentList，严禁 cmd /c 拼字符串），
    /// 绝不自动联网下载或安装任何 Python 包；自带 30 秒超时与最大输出字节保护。
    /// </summary>
    public static class MarkItDownBridge
    {
        public const int DefaultTimeoutMs = 30_000;
        public const int MaxOutputChars = 10 * 1024 * 1024;

        private static readonly object DetectLock = new object();
        private static bool _detected;
        private static string _cachedExecutable;

        public static void RefreshDetection()
        {
            lock (DetectLock)
            {
                _detected = false;
                _cachedExecutable = null;
            }
        }

        public static string FindExecutable(string customPath = null)
        {
            if (!string.IsNullOrWhiteSpace(customPath))
            {
                string trimmed = customPath.Trim().Trim('"');
                if (File.Exists(trimmed)) return trimmed;
            }

            lock (DetectLock)
            {
                if (_detected) return _cachedExecutable;
                _cachedExecutable = ProbePath();
                _detected = true;
                return _cachedExecutable;
            }
        }

        private static string ProbePath()
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            string[] dirs = pathEnv.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries);
            string[] names = OperatingSystem.IsWindows()
                ? new[] { "markitdown.exe", "markitdown.cmd", "markitdown.bat", "markitdown" }
                : new[] { "markitdown" };

            foreach (string dir in dirs)
            {
                string cleanDir = dir.Trim().Trim('"');
                if (cleanDir.Length == 0) continue;
                foreach (string name in names)
                {
                    try
                    {
                        string candidate = Path.Combine(cleanDir, name);
                        if (File.Exists(candidate)) return candidate;
                    }
                    catch (Exception) { }
                }
            }
            return null;
        }

        /// <summary>是否是 Windows 批处理脚本（.cmd / .bat），此类入口会经过 cmd.exe 解析参数。</summary>
        public static bool IsBatchScript(string exePath)
        {
            if (string.IsNullOrWhiteSpace(exePath)) return false;
            string ext = Path.GetExtension(exePath.Trim().Trim('"'));
            return string.Equals(ext, ".cmd", StringComparison.OrdinalIgnoreCase)
                || string.Equals(ext, ".bat", StringComparison.OrdinalIgnoreCase);
        }

        /// <summary>是否包含可能被 cmd.exe 解释为命令分隔或变量展开的元字符（BatBadBut 防护）。</summary>
        public static bool ContainsCmdMetacharacters(string path)
        {
            if (string.IsNullOrEmpty(path)) return false;
            return path.IndexOfAny(new[] { '&', '|', '^', '%', '!', '(', ')', '<', '>', '\r', '\n', '"', ';' }) >= 0;
        }

        public static ImportResult ConvertFile(
            string inputPath,
            string customExecutable = null,
            CancellationToken ct = default,
            int timeoutMs = DefaultTimeoutMs)
        {
            const string engine = "markitdown CLI";
            string exe = FindExecutable(customExecutable);
            if (string.IsNullOrEmpty(exe))
            {
                return ImportResult.Fail(
                    inputPath,
                    engine,
                    "未检测到本机 markitdown CLI，无法直接转换 PDF。\n\n"
                    + "内置转换器已原生离线支持 .docx / .xlsx / .pptx / .html / .csv / .tsv / .json / .xml；\n"
                    + "如需转换 .pdf，可在本机终端安装：\n"
                    + "  pip install markitdown\n"
                    + "安装后无需重启，或在「设置」中指定 markitdown 路径即可自动启用。");
            }

            if (OperatingSystem.IsWindows() && IsBatchScript(exe) && ContainsCmdMetacharacters(inputPath))
            {
                return ImportResult.Fail(
                    inputPath,
                    engine,
                    "出于安全考虑，当前检测到 markitdown 为批处理脚本（" + Path.GetFileName(exe) + "），"
                    + "已拒绝包含特殊命令字符（如 & | ^ % ! ( ) < > \" ;）的文件路径。\n\n"
                    + "请重命名文件移除特殊字符，或在「设置」中直接指定 markitdown.exe。");
            }

            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = exe,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                psi.ArgumentList.Add(inputPath);

                using (var proc = new Process { StartInfo = psi })
                {
                    var stdout = new StringBuilder();
                    var stderr = new StringBuilder();
                    bool outputTruncated = false;

                    proc.OutputDataReceived += (s, e) =>
                    {
                        if (e.Data == null || outputTruncated) return;
                        if (stdout.Length + e.Data.Length > MaxOutputChars)
                        {
                            outputTruncated = true;
                            return;
                        }
                        if (stdout.Length > 0) stdout.Append('\n');
                        stdout.Append(e.Data);
                    };
                    proc.ErrorDataReceived += (s, e) =>
                    {
                        if (e.Data == null || stderr.Length > 16 * 1024) return;
                        if (stderr.Length > 0) stderr.Append('\n');
                        stderr.Append(e.Data);
                    };

                    if (!proc.Start())
                        return ImportResult.Fail(inputPath, engine, "启动 markitdown 进程失败。");

                    proc.BeginOutputReadLine();
                    proc.BeginErrorReadLine();

                    int waited = 0;
                    const int step = 100;
                    while (!proc.HasExited)
                    {
                        if (ct.IsCancellationRequested || waited >= timeoutMs)
                        {
                            try { proc.Kill(entireProcessTree: true); } catch (Exception) { }
                            if (ct.IsCancellationRequested)
                                return ImportResult.Fail(inputPath, engine, "转换已取消。");
                            return ImportResult.Fail(inputPath, engine, "markitdown 转换超时（超过 30 秒），已终止进程。");
                        }
                        proc.WaitForExit(step);
                        waited += step;
                    }
                    proc.WaitForExit();

                    if (proc.ExitCode != 0)
                    {
                        string errDetail = stderr.ToString().Trim();
                        return ImportResult.Fail(inputPath, engine,
                            "markitdown 转换失败（退出码 " + proc.ExitCode + "）"
                            + (errDetail.Length > 0 ? "：\n" + errDetail : "。"));
                    }

                    var res = new ImportResult
                    {
                        Success = true,
                        SourcePath = inputPath,
                        SuggestedFileName = ImportResult.SuggestMdName(inputPath),
                        EngineName = engine,
                        Markdown = stdout.ToString()
                    };
                    if (outputTruncated) res.Warnings.Add("输出超过 10MB 上限，已截断。");
                    return res;
                }
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(inputPath, engine, "调用 markitdown 失败：" + ex.Message);
            }
        }
    }
}
