using System;
using System.Collections.Concurrent;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace MdViewer
{
    /// <summary>
    /// 极简异步缓冲日志：UI 线程仅入队零磁盘阻塞，后台单任务批量追加写盘，永不抛异常。
    /// 文件位置：%APPDATA%\MdViewer\app.log，超过 512 KB 轮转成 app.1.log。
    /// </summary>
    public static class Log
    {
        private const long MaxBytes = 512 * 1024;
        private static readonly object WriteGate = new object();
        private static readonly ConcurrentQueue<string> Queue = new ConcurrentQueue<string>();
        private static int _draining;
        private static string _dir = string.Empty;

        public static void Init(string dir)
        {
            _dir = dir ?? string.Empty;
        }

        public static string Dir => _dir;
        public static string FilePath => Path.Combine(_dir, "app.log");

        public static void Info(string message) => Enqueue("INFO", message, null);

        public static void Error(string where, Exception ex) => Enqueue("ERROR", where, ex);

        /// <summary>同步刷盘队列中已产生的日志（退出前或打点汇总后调用）。</summary>
        public static void Flush()
        {
            DrainCore();
        }

        private static void Enqueue(string level, string message, Exception ex)
        {
            try
            {
                if (_dir.Length == 0) return;

                var sb = new StringBuilder(128);
                sb.Append(DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff"))
                  .Append(" [").Append(level).Append("] ").Append(message);
                if (ex != null)
                {
                    sb.AppendLine();
                    sb.Append(ex.GetType().FullName).Append(": ").Append(ex.Message);
                    if (!string.IsNullOrEmpty(ex.StackTrace)) sb.AppendLine().Append(ex.StackTrace);
                }
                sb.AppendLine();

                Queue.Enqueue(sb.ToString());
                if (Interlocked.CompareExchange(ref _draining, 1, 0) == 0)
                {
                    _ = Task.Run(DrainAsyncLoop);
                }
            }
            catch { }
        }

        private static void DrainAsyncLoop()
        {
            try
            {
                DrainCore();
            }
            finally
            {
                Interlocked.Exchange(ref _draining, 0);
                // 防止在清空与释放标志之间的竞态漏写最后一条
                if (!Queue.IsEmpty && Interlocked.CompareExchange(ref _draining, 1, 0) == 0)
                {
                    _ = Task.Run(DrainAsyncLoop);
                }
            }
        }

        private static void DrainCore()
        {
            try
            {
                if (_dir.Length == 0 || Queue.IsEmpty) return;

                var batch = new StringBuilder(512);
                while (Queue.TryDequeue(out string entry))
                {
                    batch.Append(entry);
                }
                if (batch.Length == 0) return;

                lock (WriteGate)
                {
                    if (!Directory.Exists(_dir)) Directory.CreateDirectory(_dir);
                    string path = FilePath;

                    var fi = new FileInfo(path);
                    if (fi.Exists && fi.Length > MaxBytes)
                    {
                        string backup = Path.Combine(_dir, "app.1.log");
                        try
                        {
                            if (File.Exists(backup)) File.Delete(backup);
                            File.Move(path, backup);
                        }
                        catch { }
                    }

                    File.AppendAllText(path, batch.ToString(), Encoding.UTF8);
                }
            }
            catch { }
        }
    }
}
