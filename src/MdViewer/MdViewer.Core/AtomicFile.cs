using System;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization.Metadata;
using System.Threading;

namespace MdViewer.Core
{
    /// <summary>
    /// 安全的文件读写。
    ///
    /// 写入走 临时文件 → 原子替换，磁盘上永远只有"完整的旧版本"或"完整的新版本"；
    /// 每次写入前把旧文件留一份 .bak；读取到损坏 JSON 时隔离坏文件并回退到 .bak。
    /// </summary>
    public static class AtomicFile
    {
        /// <summary>出错时的回调（由主程序接到日志上；为 null 则静默）。</summary>
        public static volatile Action<string, Exception> ErrorHandler;

        /// <summary>固定分片锁（64 桶）：按路径哈希串行化读写，不会随访问路径数无限增长。</summary>
        private static readonly object[] LockStripes = CreateStripes(64);

        private static object[] CreateStripes(int count)
        {
            var arr = new object[count];
            for (int i = 0; i < count; i++) arr[i] = new object();
            return arr;
        }

        private static object GateFor(string fullPath)
        {
            int hash = StringComparer.OrdinalIgnoreCase.GetHashCode(fullPath ?? string.Empty);
            return LockStripes[(hash & 0x7FFFFFFF) % LockStripes.Length];
        }

        /// <summary>
        /// keepBackup=true 时先把旧文件复制成 .bak（配置 / 缓存用）；
        /// 写用户文档时传 false，避免在用户目录里凭空多出 foo.md.bak。
        /// </summary>
        public static void WriteAllText(string path, string content, bool keepBackup = true)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("path 不能为空", nameof(path));

            string full = Path.GetFullPath(path);
            lock (GateFor(full))
            {
                string dir = Path.GetDirectoryName(full);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

                // 临时文件名带随机后缀：并发写同一个文件时不会互相踩 .tmp
                string tmp = full + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    File.WriteAllText(tmp, content ?? string.Empty, new UTF8Encoding(false));
                    BackupAndReplace(full, tmp, keepBackup);
                }
                finally
                {
                    try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { }
                }
            }
        }

        /// <summary>
        /// 原子写入二进制内容（图片等）。跟文本版走同一套「临时文件 → 备份 → 替换」流程，
        /// 免得图片写一半被别处读到。
        /// </summary>
        public static void WriteAllBytes(string path, byte[] content, bool keepBackup = true)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("path 不能为空", nameof(path));

            string full = Path.GetFullPath(path);
            lock (GateFor(full))
            {
                string dir = Path.GetDirectoryName(full);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

                string tmp = full + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    File.WriteAllBytes(tmp, content ?? Array.Empty<byte>());
                    BackupAndReplace(full, tmp, keepBackup);
                }
                finally
                {
                    try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { }
                }
            }
        }

        /// <summary>把完全写好的 tmp 替换成正式文件；keepBackup 时才先留 .bak。</summary>
        private static void BackupAndReplace(string full, string tmp, bool keepBackup)
        {
            try
            {
                if (keepBackup && File.Exists(full))
                {
                    string bak = full + ".bak";
                    // 直接覆盖拷贝，不先 Delete，消除 .bak 短暂消失的并发空窗
                    File.Copy(full, bak, true);
                }
            }
            catch (Exception ex) { Report("备份失败: " + full, ex); }

            File.Move(tmp, full, true);
        }

        /// <summary>
        /// 反序列化 JSON。主文件损坏（JsonException / 空内容）时隔离它并回退到 .bak；
        /// 遇到瞬时文件占用（IOException）时短暂重试，绝不误把正常配置隔离成 .corrupt。
        /// </summary>
        public static T ReadJson<T>(string path, JsonSerializerOptions options) where T : class
        {
            if (string.IsNullOrEmpty(path)) return null;

            string full = Path.GetFullPath(path);
            lock (GateFor(full))
            {
                bool corrupt;
                if (TryDeserialize(full, options, out T value, out corrupt)) return value;

                if (corrupt) Quarantine(full);

                bool bakCorrupt;
                if (TryDeserialize(full + ".bak", options, out value, out bakCorrupt))
                {
                    Report("已从备份恢复: " + full, null);
                    return value;
                }
                return null;
            }
        }

        /// <summary>反序列化 JSON（源生成 JsonTypeInfo 重载，避免冷启动反射构图）。</summary>
        public static T ReadJsonTyped<T>(string path, JsonTypeInfo<T> typeInfo) where T : class
        {
            if (string.IsNullOrEmpty(path)) return null;

            string full = Path.GetFullPath(path);
            lock (GateFor(full))
            {
                bool corrupt;
                if (TryDeserialize(full, typeInfo, out T value, out corrupt)) return value;

                if (corrupt) Quarantine(full);

                bool bakCorrupt;
                if (TryDeserialize(full + ".bak", typeInfo, out value, out bakCorrupt))
                {
                    Report("已从备份恢复: " + full, null);
                    return value;
                }
                return null;
            }
        }

        /// <summary>序列化为 JSON 并原子写入。</summary>
        public static void WriteJson<T>(string path, T value, JsonSerializerOptions options)
        {
            WriteAllText(path, JsonSerializer.Serialize(value, options));
        }

        /// <summary>序列化为 JSON 并原子写入（源生成 JsonTypeInfo 重载）。</summary>
        public static void WriteJsonTyped<T>(string path, T value, JsonTypeInfo<T> typeInfo)
        {
            WriteAllText(path, JsonSerializer.Serialize(value, typeInfo));
        }

        private static bool TryDeserialize<T>(string path, JsonTypeInfo<T> typeInfo,
            out T value, out bool corrupt) where T : class
        {
            value = null;
            corrupt = false;

            for (int attempt = 0; attempt < 3; attempt++)
            {
                try
                {
                    if (!File.Exists(path)) return false;

                    string s;
                    using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read,
                        FileShare.ReadWrite | FileShare.Delete))
                    using (var reader = new StreamReader(stream, Encoding.UTF8))
                    {
                        s = reader.ReadToEnd();
                    }

                    if (string.IsNullOrWhiteSpace(s))
                    {
                        corrupt = true;
                        return false;
                    }

                    value = JsonSerializer.Deserialize(s, typeInfo);
                    if (value == null)
                    {
                        corrupt = true;
                        return false;
                    }
                    return true;
                }
                catch (JsonException ex)
                {
                    corrupt = true;
                    Report("JSON 解析失败: " + path, ex);
                    return false;
                }
                catch (IOException ex)
                {
                    if (attempt < 2)
                    {
                        Thread.Sleep(25);
                        continue;
                    }
                    Report("文件正被占用，跳过隔离: " + path, ex);
                    return false;
                }
                catch (Exception ex)
                {
                    Report("读取 JSON 失败: " + path, ex);
                    return false;
                }
            }
            return false;
        }

        private static bool TryDeserialize<T>(string path, JsonSerializerOptions options,
            out T value, out bool corrupt) where T : class
        {
            value = null;
            corrupt = false;

            for (int attempt = 0; attempt < 3; attempt++)
            {
                try
                {
                    if (!File.Exists(path)) return false;

                    string s;
                    using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read,
                        FileShare.ReadWrite | FileShare.Delete))
                    using (var reader = new StreamReader(stream, Encoding.UTF8))
                    {
                        s = reader.ReadToEnd();
                    }

                    if (string.IsNullOrWhiteSpace(s))
                    {
                        corrupt = true;
                        return false;
                    }

                    value = JsonSerializer.Deserialize<T>(s, options);
                    if (value == null)
                    {
                        corrupt = true;
                        return false;
                    }
                    return true;
                }
                catch (JsonException ex)
                {
                    corrupt = true;
                    Report("JSON 解析失败: " + path, ex);
                    return false;
                }
                catch (IOException ex)
                {
                    if (attempt < 2)
                    {
                        Thread.Sleep(25);
                        continue;
                    }
                    Report("文件正被占用，跳过隔离: " + path, ex);
                    return false;
                }
                catch (Exception ex)
                {
                    Report("读取 JSON 失败: " + path, ex);
                    return false;
                }
            }
            return false;
        }

        /// <summary>把损坏文件改名留档（最多保留 5 份，防止无限堆积）。</summary>
        private static void Quarantine(string path)
        {
            try
            {
                if (!File.Exists(path)) return;
                string dir = Path.GetDirectoryName(path);
                if (string.IsNullOrEmpty(dir)) dir = ".";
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
            catch (Exception ex) { Report("隔离损坏文件失败: " + path, ex); }
        }

        private static void Report(string message, Exception ex)
        {
            var handler = ErrorHandler;
            if (handler == null) return;
            try { handler(message, ex); } catch { }
        }
    }
}
