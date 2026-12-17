using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text;

namespace MdViewer
{
    /// <summary>
    /// 启动阶段毫秒级打点：记录从进程进入 OnStartup 到首页正文就绪的各个里程碑，
    /// 首次启动完成时汇总输出一行到 app.log，便于量化冷/热启动耗时，平时零开销。
    /// </summary>
    internal static class StartupPerf
    {
        private static readonly object Gate = new object();
        private static Stopwatch _sw;
        private static readonly List<KeyValuePair<string, long>> Marks = new List<KeyValuePair<string, long>>(16);
        private static bool _flushed;

        public static void Begin()
        {
            lock (Gate)
            {
                _sw = Stopwatch.StartNew();
                Marks.Clear();
                _flushed = false;
                Marks.Add(new KeyValuePair<string, long>("OnStartup", 0));
            }
        }

        public static void Mark(string stage)
        {
            if (string.IsNullOrEmpty(stage)) return;
            lock (Gate)
            {
                if (_sw == null || _flushed) return;
                long ms = _sw.ElapsedMilliseconds;
                // 防止超过 30 秒的普通会话操作被当成启动打点
                if (ms > 30000)
                {
                    _flushed = true;
                    return;
                }
                for (int i = 0; i < Marks.Count; i++)
                {
                    if (string.Equals(Marks[i].Key, stage, StringComparison.Ordinal)) return;
                }
                Marks.Add(new KeyValuePair<string, long>(stage, ms));
            }
        }

        public static void FlushSummary(string finalStage)
        {
            string line;
            lock (Gate)
            {
                if (_sw == null || _flushed) return;
                long total = _sw.ElapsedMilliseconds;
                if (!string.IsNullOrEmpty(finalStage))
                {
                    bool exists = false;
                    for (int i = 0; i < Marks.Count; i++)
                    {
                        if (string.Equals(Marks[i].Key, finalStage, StringComparison.Ordinal))
                        {
                            exists = true;
                            break;
                        }
                    }
                    if (!exists) Marks.Add(new KeyValuePair<string, long>(finalStage, total));
                }

                _flushed = true;
                var sb = new StringBuilder(256);
                sb.Append("启动耗时(ms): Total=").Append(total).Append(" | ");
                for (int i = 0; i < Marks.Count; i++)
                {
                    if (i > 0) sb.Append(", ");
                    sb.Append(Marks[i].Key).Append('=').Append(Marks[i].Value);
                }
                line = sb.ToString();
            }
            Log.Info(line);
        }
    }
}
