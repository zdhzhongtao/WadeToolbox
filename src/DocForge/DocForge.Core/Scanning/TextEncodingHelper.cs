using System;
using System.IO;
using System.Text;

namespace DocForge.Core.Scanning
{
    /// <summary>
    /// 文本编码探测与回写：BOM（UTF-8 / UTF-16）→ 严格 UTF-8 → GB18030 回退。
    /// 与 DuckLens 的 EncodingDetector 思路保持一致，保证 GBK 导出的 CSV/TXT/配置不会变乱码。
    /// </summary>
    public static class TextEncodingHelper
    {
        public static readonly Encoding StrictUtf8 = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);
        public static readonly Encoding Utf8NoBom = new UTF8Encoding(false);
        private static readonly Encoding Gb18030;

        static TextEncodingHelper()
        {
            // 静态字段初始化早于构造函数体执行，GB18030 必须在注册编码提供程序之后再创建
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
            Gb18030 = Encoding.GetEncoding("GB18030");
        }

        /// <summary>按 BOM → 严格 UTF-8 → GB18030 顺序解码；bytes 为空时返回空串。</summary>
        public static bool TryDecode(byte[] bytes, out string text, out Encoding encoding, out bool hasBom)
        {
            text = null;
            encoding = Utf8NoBom;
            hasBom = false;
            if (bytes == null) return false;

            try
            {
                if (bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF)
                {
                    hasBom = true;
                    encoding = Encoding.UTF8;
                    text = DecodeLenient(StrictUtf8, bytes, 3, bytes.Length - 3);
                    return true;
                }
                if (bytes.Length >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE)
                {
                    hasBom = true;
                    encoding = Encoding.Unicode;
                    text = encoding.GetString(bytes, 2, bytes.Length - 2);
                    return true;
                }
                if (bytes.Length >= 2 && bytes[0] == 0xFE && bytes[1] == 0xFF)
                {
                    hasBom = true;
                    encoding = Encoding.BigEndianUnicode;
                    text = encoding.GetString(bytes, 2, bytes.Length - 2);
                    return true;
                }

                try
                {
                    text = StrictUtf8.GetString(bytes);
                    encoding = Utf8NoBom;
                    return true;
                }
                catch (DecoderFallbackException)
                {
                    // 非法 UTF-8 字节序列：回退 GB18030
                }

                text = Gb18030.GetString(bytes);
                encoding = Gb18030;
                return true;
            }
            catch (DecoderFallbackException)
            {
                text = Utf8NoBom.GetString(bytes);
                encoding = Utf8NoBom;
                hasBom = false;
                return true;
            }
        }

        private static string DecodeLenient(Encoding strict, byte[] bytes, int index, int count)
        {
            try
            {
                return strict.GetString(bytes, index, count);
            }
            catch (DecoderFallbackException)
            {
                return Utf8NoBom.GetString(bytes, index, count);
            }
        }

        /// <summary>按指定编码回写文本；hasBom 为 true 时补回编码对应的 BOM。</summary>
        public static byte[] Encode(string text, Encoding encoding, bool hasBom)
        {
            Encoding enc = encoding ?? Utf8NoBom;
            byte[] body = enc.GetBytes(text ?? string.Empty);
            if (!hasBom) return body;

            byte[] preamble = enc.GetPreamble();
            if (preamble == null || preamble.Length == 0) return body;
            byte[] result = new byte[preamble.Length + body.Length];
            Buffer.BlockCopy(preamble, 0, result, 0, preamble.Length);
            Buffer.BlockCopy(body, 0, result, preamble.Length, body.Length);
            return result;
        }

        public static string ReadFileText(string filePath, out Encoding encoding, out bool hasBom)
        {
            encoding = Utf8NoBom;
            hasBom = false;
            byte[] bytes = File.ReadAllBytes(filePath);
            TryDecode(bytes, out string text, out encoding, out hasBom);
            return text;
        }
    }
}
