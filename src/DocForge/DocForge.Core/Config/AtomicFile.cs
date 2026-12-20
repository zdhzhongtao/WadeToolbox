using System;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization.Metadata;

namespace DocForge.Core.Config
{
    /// <summary>
    /// 安全原子文件读写（.tmp → .bak → 目标文件），写入先 Flush 到磁盘再替换，损坏自动隔离并尝试从 .bak 恢复。
    /// </summary>
    public static class AtomicFile
    {
        public static Action<string, Exception> ErrorHandler;

        public static void WriteAllText(string path, string content, bool writeBackup = true)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("path 不能为空", nameof(path));

            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

            string tmp = path + ".tmp";
            byte[] bytes = new UTF8Encoding(false).GetBytes(content ?? string.Empty);
            using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                fs.Write(bytes, 0, bytes.Length);
                fs.Flush(true);
            }

            if (writeBackup)
            {
                try
                {
                    if (File.Exists(path))
                    {
                        File.Copy(path, path + ".bak", true);
                    }
                }
                catch (Exception ex)
                {
                    Report("备份失败: " + path, ex);
                }
            }

            File.Move(tmp, path, true);
        }

        public static void WriteAllBytes(string path, byte[] bytes, bool writeBackup = false)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("path 不能为空", nameof(path));
            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

            string tmp = path + ".tmp";
            using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                if (bytes != null && bytes.Length > 0)
                    fs.Write(bytes, 0, bytes.Length);
                fs.Flush(true);
            }

            if (writeBackup)
            {
                try
                {
                    if (File.Exists(path))
                        File.Copy(path, path + ".bak", true);
                }
                catch (Exception ex)
                {
                    Report("备份失败: " + path, ex);
                }
            }

            File.Move(tmp, path, true);
        }

        public static T ReadJson<T>(string path, JsonTypeInfo<T> typeInfo) where T : class
        {
            if (TryDeserialize(path, typeInfo, out T value)) return value;

            Quarantine(path);

            if (TryDeserialize(path + ".bak", typeInfo, out value))
            {
                Report("已从备份恢复: " + path, null);
                return value;
            }
            return null;
        }

        private static bool TryDeserialize<T>(string path, JsonTypeInfo<T> typeInfo, out T value) where T : class
        {
            value = null;
            try
            {
                if (!File.Exists(path)) return false;
                string text = File.ReadAllText(path, Encoding.UTF8);
                if (string.IsNullOrWhiteSpace(text)) return false;
                value = JsonSerializer.Deserialize(text, typeInfo);
                return value != null;
            }
            catch (Exception ex)
            {
                Report("JSON 解析失败: " + path, ex);
                return false;
            }
        }

        private static void Quarantine(string path)
        {
            try
            {
                if (!File.Exists(path)) return;
                string dir = Path.GetDirectoryName(path) ?? ".";
                string name = Path.GetFileName(path);
                string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss-fff");
                File.Move(path, Path.Combine(dir, name + ".corrupt-" + stamp), true);

                string[] olds = Directory.GetFiles(dir, name + ".corrupt-*");
                if (olds.Length > 5)
                {
                    Array.Sort(olds, StringComparer.Ordinal);
                    for (int i = 0; i < olds.Length - 5; i++)
                    {
                        try { File.Delete(olds[i]); } catch { }
                    }
                }
            }
            catch (Exception ex)
            {
                Report("隔离损坏文件失败: " + path, ex);
            }
        }

        private static void Report(string message, Exception ex)
        {
            try { ErrorHandler?.Invoke(message, ex); } catch { }
        }
    }
}
