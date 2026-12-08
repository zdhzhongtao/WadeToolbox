using System;

namespace MdViewer.Core
{
    /// <summary>文档阅读统计：中英混合字数 + 预计阅读时间。</summary>
    public sealed class ReadingStats
    {
        public int Characters { get; set; }
        public int Words { get; set; }
        public int Minutes { get; set; }

        /// <summary>状态栏紧凑展示，例如「3,420 字 · 约 8 分钟」。</summary>
        public string Summary
        {
            get
            {
                if (Words <= 0 && Characters <= 0) return "0 字";
                int count = Words > 0 ? Words : Characters;
                string minText = Minutes <= 1 ? "约 1 分钟" : "约 " + Minutes + " 分钟";
                return count.ToString("N0") + " 字 · " + minText;
            }
        }

        /// <summary>
        /// 统计 Markdown / 纯文本的阅读字数与预计耗时：
        /// - 每个汉字/假名/韩文字符算 1 字（阅读速度约 380 字/分）
        /// - 连续的拉丁字母/数字算 1 词（阅读速度约 200 词/分）
        /// </summary>
        public static ReadingStats Analyze(string text)
        {
            if (string.IsNullOrEmpty(text))
                return new ReadingStats { Characters = 0, Words = 0, Minutes = 0 };

            int cjk = 0;
            int latinWords = 0;
            bool inLatin = false;

            for (int i = 0; i < text.Length; i++)
            {
                char ch = text[i];
                if (IsCjk(ch))
                {
                    cjk++;
                    inLatin = false;
                }
                else if (char.IsLetterOrDigit(ch))
                {
                    if (!inLatin)
                    {
                        latinWords++;
                        inLatin = true;
                    }
                }
                else if (ch == '\'' || ch == '-')
                {
                    // 连字符或英文缩写内部不断词
                }
                else
                {
                    inLatin = false;
                }
            }

            int totalWords = cjk + latinWords;
            double rawMinutes = cjk / 380.0 + latinWords / 200.0;
            int minutes = totalWords == 0 ? 0 : Math.Max(1, (int)Math.Ceiling(rawMinutes));

            return new ReadingStats
            {
                Characters = text.Length,
                Words = totalWords,
                Minutes = minutes
            };
        }

        private static bool IsCjk(char ch)
        {
            return (ch >= 0x4E00 && ch <= 0x9FFF)
                || (ch >= 0x3400 && ch <= 0x4DBF)
                || (ch >= 0x3040 && ch <= 0x30FF)
                || (ch >= 0xAC00 && ch <= 0xD7AF);
        }
    }
}
