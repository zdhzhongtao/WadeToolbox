using System;
using System.IO;
using System.Text;
using System.Text.Json;

namespace DuckLens.Core.Persistence
{
    /// <summary>
    /// 原子文件读写：写 .tmp → 备份 .bak → 原子替换目标；损坏时隔离并回退 .bak。
    /// </summary>
    public static class AtomicFile
    {
        public static Action<string, Exception> ErrorHandler;

        public static void WriteAllText(string path, string content)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("path 不能为空", nameof(path));

            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

            string tmp = path + ".tmp";
            try
            {
                File.WriteAllText(tmp, content ?? string.Empty, new UTF8Encoding(false));

                try
                {
                    if (File.Exists(path))
                    {
                        string bak = path + ".bak";
                        File.Copy(path, bak, true);
                    }
                }
                catch (Exception ex)
                {
                    Report("备份失败: " + path, ex);
                }

                File.Move(tmp, path, true);
            }
            catch
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                throw;
            }
        }

        public static T ReadJson<T>(string path, JsonSerializerOptions options) where T : class
        {
            if (TryDeserialize(path, options, out T value)) return value;

            Quarantine(path);

            if (TryDeserialize(path + ".bak", options, out value))
            {
                Report("已从备份恢复: " + path, null);
                return value;
            }
            return null;
        }

        public static void WriteJson<T>(string path, T value, JsonSerializerOptions options)
        {
            WriteAllText(path, JsonSerializer.Serialize(value, options));
        }

        private static bool TryDeserialize<T>(string path, JsonSerializerOptions options, out T value) where T : class
        {
            value = null;
            try
            {
                if (!File.Exists(path)) return false;
                string s = File.ReadAllText(path, Encoding.UTF8);
                if (string.IsNullOrWhiteSpace(s)) return false;
                value = JsonSerializer.Deserialize<T>(s, options);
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
                string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss");
                File.Move(path, Path.Combine(dir, name + ".corrupt-" + stamp), true);

                var olds = Directory.GetFiles(dir, name + ".corrupt-*");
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
