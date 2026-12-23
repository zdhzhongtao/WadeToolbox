using System;
using System.IO;
using System.Text;

namespace EdgeIconFusion.Core
{
    /// <summary>极简诊断日志：%APPDATA%\WadeToolbox\EdgeIconFusion\app.log（512 KB 轮转，永不抛异常）。</summary>
    public static class IconFusionLog
    {
        private const long MaxBytes = 512 * 1024;
        private static readonly object Gate = new object();
        private static string _dir = string.Empty;

        public static void Init(string dir)
        {
            _dir = dir ?? string.Empty;
            try { if (_dir.Length > 0) Directory.CreateDirectory(_dir); } catch { }
        }

        public static string FilePath => Path.Combine(_dir, "app.log");

        public static void Info(string message) => Write("INFO", message, null);
        public static void Error(string where, Exception ex) => Write("ERROR", where, ex);

        private static void Write(string level, string message, Exception ex)
        {
            try
            {
                if (_dir.Length == 0) return;
                lock (Gate)
                {
                    Directory.CreateDirectory(_dir);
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

                    var sb = new StringBuilder();
                    sb.Append(DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff"))
                      .Append(" [").Append(level).Append("] ").Append(message);
                    if (ex != null)
                    {
                        sb.AppendLine();
                        sb.Append(ex.GetType().FullName).Append(": ").Append(ex.Message);
                        if (!string.IsNullOrEmpty(ex.StackTrace))
                            sb.AppendLine().Append(ex.StackTrace);
                    }
                    File.AppendAllText(path, sb.ToString() + Environment.NewLine, new UTF8Encoding(false));
                }
            }
            catch { }
        }
    }
}
