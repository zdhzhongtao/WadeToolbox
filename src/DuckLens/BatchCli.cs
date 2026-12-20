using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using DuckLens.Core;
using DuckLens.Core.Engine;

namespace DuckLens
{
    /// <summary>
    /// 命令行批跑模式入口（WinExe 无控制台）：仅在带 --sql/--input/--out/--help 参数时启用，
    /// 不创建窗口、不占用 GUI 单实例互斥体。输出文件由 --out 指定，消息写入控制台（若可附加）与 app.log。
    /// </summary>
    public static class BatchCli
    {
        private const int AttachParentProcess = -1;

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AttachConsole(int dwProcessId);

        public static int Run(string[] args, string tempDir, string dataDir)
        {
            EnsureConsole();

            bool help = false;
            if (args != null)
            {
                foreach (string raw in args)
                {
                    string a = (raw ?? string.Empty).Trim();
                    if (a == "--help" || a == "-h" || a == "/?") { help = true; break; }
                }
            }
            if (help)
            {
                Console.Out.WriteLine(BatchRunner.Usage);
                return 0;
            }

            try { Log.Init(dataDir); } catch { }

            BatchOptions options;
            try
            {
                options = BatchRunner.ParseArgs(args ?? Array.Empty<string>());
            }
            catch (FriendlyException ex)
            {
                Console.Error.WriteLine(ex.Message);
                return 2;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("参数解析失败：" + ex.Message);
                return 2;
            }

            try
            {
                if (!string.IsNullOrWhiteSpace(tempDir)) Directory.CreateDirectory(tempDir);
                using var cts = new System.Threading.CancellationTokenSource();
                ConsoleCancelEventHandler handler = (sender, e) =>
                {
                    e.Cancel = true;
                    try { cts.Cancel(); } catch { }
                };
                Console.CancelKeyPress += handler;
                BatchResult result;
                try
                {
                    result = BatchRunner.Run(options, tempDir, cts.Token, n =>
                    {
                        // 每 5 万行向 stderr 报一次进度，不污染 stdout 的最终结果行
                        if (n > 0 && n % 50000 == 0) Console.Error.WriteLine($"已处理 {n:N0} 行…");
                    });
                }
                finally
                {
                    Console.CancelKeyPress -= handler;
                }

                foreach (string warning in result.Warnings)
                    Console.Error.WriteLine("提示：" + warning);
                Console.Out.WriteLine($"已导出：{result.OutputPath}（{result.Rows:N0} 行，耗时 {result.Elapsed.TotalMilliseconds:N0} ms）");
                return 0;
            }
            catch (OperationCanceledException)
            {
                Console.Error.WriteLine("批跑已取消。");
                return 1;
            }
            catch (FriendlyException ex)
            {
                Log.Error("批跑失败: " + options.SqlPath, ex);
                Console.Error.WriteLine("批跑失败：" + ex.Message);
                return 1;
            }
            catch (Exception ex)
            {
                Log.Error("批跑异常: " + options.SqlPath, ex);
                Console.Error.WriteLine("批跑失败：" + ex.Message);
                return 1;
            }
        }

        /// <summary>
        /// WinExe 从控制台启动时默认没有控制台句柄：尝试附加到父进程控制台并重开 stdout/stderr，
        /// 使 cmd / PowerShell 能直接看到输出；被重定向（管道/文件）时保持原流不动。
        /// </summary>
        private static void EnsureConsole()
        {
            try
            {
                if (!Console.IsOutputRedirected && !Console.IsErrorRedirected)
                {
                    if (AttachConsole(AttachParentProcess))
                    {
                        var stdout = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
                        Console.SetOut(stdout);
                        var stderr = new StreamWriter(Console.OpenStandardError(), new UTF8Encoding(false)) { AutoFlush = true };
                        Console.SetError(stderr);
                    }
                }
                try { Console.OutputEncoding = new UTF8Encoding(false); } catch { }
            }
            catch { }
        }
    }
}
