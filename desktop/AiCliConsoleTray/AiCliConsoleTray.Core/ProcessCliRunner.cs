using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace AiCliConsoleTray.Core
{
    /// <summary>
    /// 调用 aicli.cmd（隐藏控制台、UTF-8 输出）：
    /// 1. cmd 参数按 Windows 命令行规则拼接（不使用 ArgumentList 触发 .NET 额外转义）；
    /// 2. stdout/stderr 异步并发读取，WaitForExitAsync + 超时取消可真正生效，避免管道死锁；
    /// 3. 自动定位仓库相对路径（向上逐级查找 cli\tools\AiCliConsole\aicli.cmd，兼容单文件发布到桌面）。
    /// </summary>
    public sealed class ProcessCliRunner : ICliRunner
    {
        private readonly string _configuredPath;

        public ProcessCliRunner(string configuredPath = "")
        {
            _configuredPath = (configuredPath ?? "").Trim().Trim('"');
        }

        /// <summary>Resolve the CLI entry: settings override, env var, repo-relative path (walking up), then PATH.</summary>
        public string ResolveCommand()
        {
            var candidates = new List<string>();
            if (!string.IsNullOrWhiteSpace(_configuredPath))
            {
                candidates.Add(_configuredPath);
                if (!Path.IsPathRooted(_configuredPath))
                {
                    try
                    {
                        candidates.Add(Path.Combine(
                            Path.GetDirectoryName(Environment.ProcessPath) ?? AppContext.BaseDirectory,
                            _configuredPath));
                    }
                    catch (Exception) { }
                }
            }
            string env = Environment.GetEnvironmentVariable("AICLI_CMD");
            if (!string.IsNullOrWhiteSpace(env)) candidates.Add(env.Trim().Trim('"'));

            // 向上逐级查找仓库相对路径（覆盖 bin\Release\net10.0-windows 与发布到仓库外的情形）
            try
            {
                string dir = AppContext.BaseDirectory;
                for (int level = 0; level < 8 && !string.IsNullOrEmpty(dir); level++)
                {
                    candidates.Add(Path.Combine(dir, "cli", "tools", "AiCliConsole", "aicli.cmd"));
                    DirectoryInfo parent = Directory.GetParent(dir);
                    if (parent == null) break;
                    dir = parent.FullName;
                }
            }
            catch (Exception) { }

            foreach (string candidate in candidates)
            {
                if (string.IsNullOrWhiteSpace(candidate)) continue;
                string full = candidate;
                if (!Path.IsPathRooted(full))
                {
                    try { full = Path.GetFullPath(full); }
                    catch (Exception) { continue; }
                }
                if (File.Exists(full)) return full;
            }

            // 最后尝试 PATH
            string fromPath = FindOnPath("aicli.cmd");
            if (!string.IsNullOrEmpty(fromPath)) return fromPath;
            return string.Empty;
        }

        private static string FindOnPath(string fileName)
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string raw in pathEnv.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string dir = raw.Trim().Trim('"');
                if (dir.Length == 0) continue;
                try
                {
                    string candidate = Path.Combine(dir, fileName);
                    if (File.Exists(candidate)) return candidate;
                }
                catch (Exception) { }
            }
            return string.Empty;
        }

        public CliResult Run(IReadOnlyList<string> arguments, int timeoutMs = 20000)
        {
            string command = ResolveCommand();
            if (string.IsNullOrEmpty(command))
            {
                return new CliResult
                {
                    ExitCode = -2,
                    StandardOutput = "",
                    StandardError = "未找到 aicli.cmd：请在设置中填写路径、设置环境变量 AICLI_CMD，或将 cli\\tools\\AiCliConsole 加入 PATH。"
                };
            }

            string comSpec = Environment.GetEnvironmentVariable("ComSpec");
            if (string.IsNullOrWhiteSpace(comSpec)) comSpec = "cmd.exe";

            var psi = new ProcessStartInfo
            {
                FileName = comSpec,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
            };
            // /s 配合外层引号：cmd /d /s /c ""C:\path with space\aicli.cmd" status --json"
            psi.Arguments = "/d /s /c \"" + BuildCmdLine(command, arguments) + "\"";
            try
            {
                psi.WorkingDirectory = Path.GetDirectoryName(command) ?? AppContext.BaseDirectory;
            }
            catch (Exception)
            {
                psi.WorkingDirectory = AppContext.BaseDirectory;
            }

            using Process process = new Process { StartInfo = psi };
            try
            {
                if (!process.Start())
                    throw new InvalidOperationException("无法启动 aicli.cmd。");
            }
            catch (Exception ex)
            {
                return new CliResult { ExitCode = -2, StandardError = "启动 aicli.cmd 失败：" + ex.Message };
            }

            Task<string> stdoutTask = process.StandardOutput.ReadToEndAsync();
            Task<string> stderrTask = process.StandardError.ReadToEndAsync();
            using var cts = new CancellationTokenSource(timeoutMs > 0 ? timeoutMs : 20000);
            bool exited;
            try
            {
                process.WaitForExitAsync(cts.Token).GetAwaiter().GetResult();
                exited = true;
            }
            catch (OperationCanceledException)
            {
                exited = false;
            }
            catch (AggregateException)
            {
                exited = process.HasExited;
            }

            if (!exited)
            {
                try { process.Kill(entireProcessTree: true); } catch (Exception) { }
                try { Task.WaitAll(new Task[] { stdoutTask, stderrTask }, 1000); } catch (Exception) { }
                string partialOut = stdoutTask.IsCompletedSuccessfully ? stdoutTask.Result : "";
                string partialErr = stderrTask.IsCompletedSuccessfully ? stderrTask.Result : "";
                return new CliResult
                {
                    ExitCode = -1,
                    StandardOutput = partialOut,
                    StandardError = partialErr + "\naicli 调用超时。"
                };
            }

            try { Task.WaitAll(new Task[] { stdoutTask, stderrTask }, 2000); } catch (Exception) { }
            string stdout = stdoutTask.Status == TaskStatus.RanToCompletion ? stdoutTask.Result : "";
            string stderr = stderrTask.Status == TaskStatus.RanToCompletion ? stderrTask.Result : "";
            int exitCode;
            try { exitCode = process.ExitCode; } catch (Exception) { exitCode = -1; }
            return new CliResult { ExitCode = exitCode, StandardOutput = stdout, StandardError = stderr };
        }

        /// <summary>按 Windows cmd 规则拼接命令行：仅在含空白/特殊字符时加双引号，内部引号不转义为 \"。</summary>
        public static string BuildCmdLine(string command, IEnumerable<string> arguments)
        {
            var parts = new List<string> { QuoteForCmd(command) };
            if (arguments != null)
            {
                foreach (string arg in arguments)
                    parts.Add(QuoteForCmd(arg));
            }
            return string.Join(" ", parts);
        }

        public static string QuoteForCmd(string value)
        {
            if (value == null) return "\"\"";
            if (value.Length == 0) return "\"\"";
            bool needQuote = value.IndexOfAny(new[] { ' ', '\t', '&', '|', '<', '>', '^', '(', ')', ';', ',', '=' }) >= 0;
            if (!needQuote) return value;
            // cmd 中双引号由 "" 转义（而非 \"），以兼容含引号的参数
            return "\"" + value.Replace("\"", "\"\"") + "\"";
        }
    }
}
