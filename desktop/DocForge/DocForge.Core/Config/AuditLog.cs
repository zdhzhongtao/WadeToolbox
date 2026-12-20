using System;
using System.IO;
using System.Text;

namespace DocForge.Core.Config
{
    /// <summary>
    /// 审计与诊断日志：%APPDATA%\WadeToolbox\DocForge\app.log，超过 512 KB 自动轮转。
    /// 铁律：绝不记录敏感原文，仅记录操作类型、数量、规则编号、模板与豁免原因。
    /// </summary>
    public static class AuditLog
    {
        private const long MaxBytes = 512 * 1024;
        private static readonly object Gate = new object();
        private static string _dir = string.Empty;

        public static void Init(string dir)
        {
            _dir = dir ?? string.Empty;
            try
            {
                if (_dir.Length > 0) Directory.CreateDirectory(_dir);
            }
            catch { }
        }

        public static string FilePath => _dir.Length == 0 ? string.Empty : Path.Combine(_dir, "app.log");

        public static void Info(string message) => Write("INFO", message, null);

        public static void Warn(string message) => Write("WARN", message, null);

        public static void Error(string where, Exception ex) => Write("ERROR", where, ex);

        public static void RecordAction(string action, string detail)
        {
            string safeAction = string.IsNullOrWhiteSpace(action) ? "ACTION" : action.Trim();
            string safeDetail = (detail ?? string.Empty).Replace('\r', ' ').Replace('\n', ' ');
            Write("AUDIT", safeAction + " | " + safeDetail, null);
        }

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
