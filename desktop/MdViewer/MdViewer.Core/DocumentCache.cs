using System;
using System.Collections.Generic;
using System.IO;

namespace MdViewer.Core
{
    /// <summary>
    /// 文档渲染结果 LRU 缓存：按「规范路径 + 文件修改时间 + 文件大小 + 渲染参数」校验命中。
    /// 切换已打开标签时跳过重复读盘、编码探测与 Markdig / 消毒 / 目录解析，配合 Shell 热替换实现毫秒级切页；
    /// 文件在外部被修改时 mtime 或 size 变化会自动失效，也可通过 Invalidate 显式清除。
    /// </summary>
    public static class DocumentCache
    {
        public sealed class CachedEntry
        {
            public string Text { get; set; }
            public RenderedMarkdown Rendered { get; set; }
        }

        private sealed class CacheNode
        {
            public string PathKey;
            public long LastWriteTicks;
            public long FileLength;
            public bool IncludeSourceLines;
            public int TocMaxLevel;
            public string Text;
            public RenderedMarkdown Rendered;
            public int EstimatedChars;
        }

        private const int MaxEntries = 8;
        private const int MaxTotalChars = 4 * 1024 * 1024; // ~8 MB UTF-16 字符预算

        private static readonly object Gate = new object();
        private static readonly LinkedList<CacheNode> Lru = new LinkedList<CacheNode>();
        private static int _totalChars;

        public static bool TryGet(
            string fullPath,
            bool includeSourceLines,
            int tocMaxLevel,
            out CachedEntry entry)
        {
            entry = null;
            if (string.IsNullOrWhiteSpace(fullPath)) return false;

            long ticks;
            long length;
            try
            {
                var info = new FileInfo(fullPath);
                if (!info.Exists) return false;
                ticks = info.LastWriteTimeUtc.Ticks;
                length = info.Length;
            }
            catch (Exception)
            {
                return false;
            }

            string key = NormalizeKey(fullPath);
            lock (Gate)
            {
                for (var node = Lru.First; node != null; node = node.Next)
                {
                    CacheNode item = node.Value;
                    if (!string.Equals(item.PathKey, key, StringComparison.OrdinalIgnoreCase)) continue;
                    if (item.IncludeSourceLines != includeSourceLines || item.TocMaxLevel != tocMaxLevel) continue;

                    if (item.LastWriteTicks == ticks && item.FileLength == length)
                    {
                        Lru.Remove(node);
                        Lru.AddFirst(node);
                        entry = new CachedEntry { Text = item.Text, Rendered = item.Rendered };
                        return true;
                    }

                    // 磁盘文件已改动：顺手移除旧缓存
                    RemoveNodeLocked(node);
                    return false;
                }
            }
            return false;
        }

        public static void Put(
            string fullPath,
            bool includeSourceLines,
            int tocMaxLevel,
            string text,
            RenderedMarkdown rendered)
        {
            if (string.IsNullOrWhiteSpace(fullPath) || text == null || rendered == null) return;
            if (rendered.Error != null) return;

            int chars = text.Length + (rendered.BodyHtml != null ? rendered.BodyHtml.Length : 0);
            if (chars > MaxTotalChars / 2) return;

            long ticks;
            long length;
            try
            {
                var info = new FileInfo(fullPath);
                if (!info.Exists) return;
                ticks = info.LastWriteTimeUtc.Ticks;
                length = info.Length;
            }
            catch (Exception)
            {
                return;
            }

            string key = NormalizeKey(fullPath);
            lock (Gate)
            {
                for (var node = Lru.First; node != null;)
                {
                    var next = node.Next;
                    CacheNode item = node.Value;
                    if (string.Equals(item.PathKey, key, StringComparison.OrdinalIgnoreCase)
                        && item.IncludeSourceLines == includeSourceLines
                        && item.TocMaxLevel == tocMaxLevel)
                    {
                        RemoveNodeLocked(node);
                    }
                    node = next;
                }

                var fresh = new CacheNode
                {
                    PathKey = key,
                    LastWriteTicks = ticks,
                    FileLength = length,
                    IncludeSourceLines = includeSourceLines,
                    TocMaxLevel = tocMaxLevel,
                    Text = text,
                    Rendered = rendered,
                    EstimatedChars = chars
                };
                Lru.AddFirst(fresh);
                _totalChars += chars;

                while (Lru.Count > MaxEntries || (_totalChars > MaxTotalChars && Lru.Count > 1))
                {
                    RemoveNodeLocked(Lru.Last);
                }
            }
        }

        public static void Invalidate(string fullPath)
        {
            if (string.IsNullOrWhiteSpace(fullPath)) return;
            string key = NormalizeKey(fullPath);
            lock (Gate)
            {
                for (var node = Lru.First; node != null;)
                {
                    var next = node.Next;
                    if (string.Equals(node.Value.PathKey, key, StringComparison.OrdinalIgnoreCase))
                    {
                        RemoveNodeLocked(node);
                    }
                    node = next;
                }
            }
        }

        public static void Clear()
        {
            lock (Gate)
            {
                Lru.Clear();
                _totalChars = 0;
            }
        }

        private static void RemoveNodeLocked(LinkedListNode<CacheNode> node)
        {
            if (node == null) return;
            _totalChars = Math.Max(0, _totalChars - node.Value.EstimatedChars);
            Lru.Remove(node);
        }

        private static string NormalizeKey(string path)
        {
            try { return Path.GetFullPath(path); }
            catch (Exception) { return path; }
        }
    }
}
