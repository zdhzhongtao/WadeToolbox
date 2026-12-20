using System;
using System.IO;
using System.Text;

namespace DuckLens.Core.Engine
{
    /// <summary>探测结果：编码名 + 采样解码文本 + 分隔符。</summary>
    public sealed class TextFileProbe
    {
        public string EncodingName { get; set; } = "utf-8";
        public string SampleText { get; set; } = string.Empty;
        public char Delimiter { get; set; } = ',';
    }

    /// <summary>
    /// CSV / TSV 编码与分隔符探测（只读共享打开，绝不锁定或修改源文件）。
    /// 支持 UTF-8 / UTF-8 BOM / UTF-16LE / UTF-16BE / GB18030(GBK)。
    /// </summary>
    public static class EncodingDetector
    {
        private const int SampleByteCount = 128 * 1024;

        static EncodingDetector()
        {
            try { Encoding.RegisterProvider(CodePagesEncodingProvider.Instance); } catch { }
        }

        public static readonly string[] SupportedChoices =
        {
            "auto", "utf-8", "utf-8-bom", "gb18030", "utf-16le", "utf-16be"
        };

        public static TextFileProbe ProbeFile(string path, string requestedEncoding = "auto", char requestedDelimiter = '\0')
        {
            byte[] sample;
            long totalLength;
            using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                totalLength = fs.Length;
                int toRead = (int)Math.Min(SampleByteCount, totalLength);
                sample = new byte[toRead];
                int read = 0;
                while (read < toRead)
                {
                    int n = fs.Read(sample, read, toRead - read);
                    if (n <= 0) break;
                    read += n;
                }
                if (read < sample.Length) Array.Resize(ref sample, read);
            }

            bool truncated = totalLength > sample.Length;
            string encodingName;
            string text;

            if (!string.IsNullOrWhiteSpace(requestedEncoding)
                && !string.Equals(requestedEncoding, "auto", StringComparison.OrdinalIgnoreCase))
            {
                encodingName = NormalizeEncodingName(requestedEncoding);
                text = DecodeSampleWithEncoding(sample, encodingName);
            }
            else
            {
                text = DecodeSampleAuto(sample, truncated, out encodingName);
            }

            char delimiter = requestedDelimiter != '\0'
                ? requestedDelimiter
                : DetectDelimiter(text, path);

            return new TextFileProbe
            {
                EncodingName = encodingName,
                SampleText = text,
                Delimiter = delimiter
            };
        }

        public static string NormalizeEncodingName(string encodingName)
        {
            string lower = (encodingName ?? "auto").Trim().ToLowerInvariant();
            switch (lower)
            {
                case "utf8":
                case "utf-8": return "utf-8";
                case "utf8-bom":
                case "utf-8-bom": return "utf-8-bom";
                case "gbk":
                case "gb2312":
                case "cp936":
                case "gb18030": return "gb18030";
                case "utf16":
                case "utf-16":
                case "utf-16le":
                case "unicode": return "utf-16le";
                case "utf-16be": return "utf-16be";
                default: return "auto";
            }
        }

        /// <summary>DuckDB read_csv 可原生零拷贝读取 UTF-8 与 UTF-8 BOM；其余编码流式转码为临时 UTF-8 文件。</summary>
        public static bool IsNativeDuckDbEncoding(string encodingName)
        {
            string norm = NormalizeEncodingName(encodingName);
            return norm == "utf-8" || norm == "utf-8-bom";
        }

        public static Encoding GetEncoding(string encodingName)
        {
            switch (NormalizeEncodingName(encodingName))
            {
                case "utf-8-bom": return new UTF8Encoding(true, false);
                case "utf-8": return new UTF8Encoding(false, false);
                case "utf-16le": return Encoding.Unicode;
                case "utf-16be": return Encoding.BigEndianUnicode;
                case "gb18030":
                    try { return Encoding.GetEncoding("GB18030"); }
                    catch { return Encoding.Latin1; }
                default: return new UTF8Encoding(false, false);
            }
        }

        public static string DecodeSampleAuto(byte[] bytes, bool truncated, out string encodingName)
        {
            if (bytes == null || bytes.Length == 0)
            {
                encodingName = "utf-8";
                return string.Empty;
            }

            if (bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF)
            {
                encodingName = "utf-8-bom";
                int len = truncated ? TrimTrailingUtf8Sequence(bytes, 3, bytes.Length) : bytes.Length;
                return new UTF8Encoding(false, false).GetString(bytes, 3, Math.Max(0, len - 3));
            }
            if (bytes.Length >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE)
            {
                encodingName = "utf-16le";
                int len = bytes.Length - 2;
                if (truncated && (len & 1) == 1) len--;
                return Encoding.Unicode.GetString(bytes, 2, Math.Max(0, len));
            }
            if (bytes.Length >= 2 && bytes[0] == 0xFE && bytes[1] == 0xFF)
            {
                encodingName = "utf-16be";
                int len = bytes.Length - 2;
                if (truncated && (len & 1) == 1) len--;
                return Encoding.BigEndianUnicode.GetString(bytes, 2, Math.Max(0, len));
            }

            // BOM -less UTF-16 探测：ASCII 为主的 UTF-16 文本会在奇数/偶数位置出现大量 NUL 字节
            if (bytes.Length >= 4)
            {
                int evenNul = 0, oddNul = 0;
                int probe = Math.Min(bytes.Length, 4096);
                for (int i = 0; i < probe; i++)
                {
                    if (bytes[i] == 0)
                    {
                        if ((i & 1) == 0) evenNul++; else oddNul++;
                    }
                }
                if (truncated && (bytes.Length & 1) == 1) { /* 末尾可能截断半个字符 */ }
                if (oddNul > probe / 8 && evenNul < probe / 32)
                {
                    encodingName = "utf-16le";
                    int len = bytes.Length - (bytes.Length & 1);
                    return Encoding.Unicode.GetString(bytes, 0, len);
                }
                if (evenNul > probe / 8 && oddNul < probe / 32)
                {
                    encodingName = "utf-16be";
                    int len = bytes.Length - (bytes.Length & 1);
                    return Encoding.BigEndianUnicode.GetString(bytes, 0, len);
                }
            }

            try
            {
                int safeEnd = truncated ? TrimTrailingUtf8Sequence(bytes, 0, bytes.Length) : bytes.Length;
                var strictUtf8 = new UTF8Encoding(false, true);
                string text = strictUtf8.GetString(bytes, 0, safeEnd);
                encodingName = "utf-8";
                return text;
            }
            catch (DecoderFallbackException)
            {
                encodingName = "gb18030";
                try
                {
                    int safeEnd = truncated ? TrimTrailingPossibleLeadByte(bytes) : bytes.Length;
                    return Encoding.GetEncoding("GB18030").GetString(bytes, 0, safeEnd);
                }
                catch
                {
                    encodingName = "utf-8";
                    return Encoding.Latin1.GetString(bytes);
                }
            }
        }

        private static string DecodeSampleWithEncoding(byte[] bytes, string encodingName)
        {
            if (bytes == null || bytes.Length == 0) return string.Empty;
            int offset = 0;
            if (encodingName == "utf-8-bom" && bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF)
                offset = 3;
            else if (encodingName == "utf-16le" && bytes.Length >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE)
                offset = 2;
            else if (encodingName == "utf-16be" && bytes.Length >= 2 && bytes[0] == 0xFE && bytes[1] == 0xFF)
                offset = 2;

            return GetEncoding(encodingName).GetString(bytes, offset, bytes.Length - offset);
        }

        /// <summary>在缓冲区截断时回退末尾尚未闭合的 UTF-8 多字节序列，防止误判成 GB18030。</summary>
        private static int TrimTrailingUtf8Sequence(byte[] bytes, int start, int length)
        {
            int pos = length - 1;
            int continuationCount = 0;
            while (pos >= start && continuationCount < 4 && (bytes[pos] & 0xC0) == 0x80)
            {
                continuationCount++;
                pos--;
            }

            if (pos < start) return length;
            byte lead = bytes[pos];
            int expectedLen = 1;
            if ((lead & 0xE0) == 0xC0) expectedLen = 2;
            else if ((lead & 0xF0) == 0xE0) expectedLen = 3;
            else if ((lead & 0xF8) == 0xF0) expectedLen = 4;

            if (expectedLen > 1 && (length - pos) < expectedLen)
                return pos;
            return length;
        }

        private static int TrimTrailingPossibleLeadByte(byte[] bytes)
        {
            if (bytes.Length == 0) return 0;
            return bytes[bytes.Length - 1] >= 0x80 ? bytes.Length - 1 : bytes.Length;
        }

        /// <summary>在引号外统计前 15 行里逗号 / 制表符 / 分号 / 竖线出现次数，自动识别分隔符。</summary>
        public static char DetectDelimiter(string text, string pathHint)
        {
            if (!string.IsNullOrEmpty(pathHint))
            {
                string ext = Path.GetExtension(pathHint) ?? string.Empty;
                if (ext.Equals(".tsv", StringComparison.OrdinalIgnoreCase)) return '\t';
            }

            if (string.IsNullOrEmpty(text)) return ',';

            int comma = 0, tab = 0, semi = 0, bar = 0;
            bool inQuotes = false;
            int lines = 0;

            for (int i = 0; i < text.Length && lines < 15; i++)
            {
                char ch = text[i];
                if (ch == '"')
                {
                    if (inQuotes && i + 1 < text.Length && text[i + 1] == '"') { i++; continue; }
                    inQuotes = !inQuotes;
                    continue;
                }
                if (inQuotes) continue;

                if (ch == '\n') { lines++; continue; }
                if (ch == ',') comma++;
                else if (ch == '\t') tab++;
                else if (ch == ';') semi++;
                else if (ch == '|') bar++;
            }

            if (tab >= comma && tab >= semi && tab >= bar && tab > 0) return '\t';
            if (comma >= semi && comma >= bar && comma > 0) return ',';
            if (semi >= bar && semi > 0) return ';';
            if (bar > 0) return '|';
            return ',';
        }

        /// <summary>将非 UTF-8 源文件流式转码为临时 UTF-8 文件（源文件只读，绝不修改）。</summary>
        public static string TranscodeToTempUtf8(string sourcePath, string sourceEncodingName, string tempDir, System.Threading.CancellationToken ct)
        {
            Directory.CreateDirectory(tempDir);
            string tempPath = Path.Combine(tempDir, "csv_" + Guid.NewGuid().ToString("N") + ".csv");
            Encoding srcEnc = GetEncoding(sourceEncodingName);

            try
            {
                using (var srcStream = new FileStream(sourcePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var reader = new StreamReader(srcStream, srcEnc, detectEncodingFromByteOrderMarks: true, bufferSize: 65536))
                using (var dstStream = new FileStream(tempPath, FileMode.CreateNew, FileAccess.Write, FileShare.None, bufferSize: 65536))
                using (var writer = new StreamWriter(dstStream, new UTF8Encoding(false), bufferSize: 65536))
                {
                    char[] buffer = new char[32768];
                    int read;
                    while ((read = reader.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        ct.ThrowIfCancellationRequested();
                        writer.Write(buffer, 0, read);
                    }
                }
                return tempPath;
            }
            catch
            {
                try { if (File.Exists(tempPath)) File.Delete(tempPath); } catch { }
                throw;
            }
        }
    }
}
