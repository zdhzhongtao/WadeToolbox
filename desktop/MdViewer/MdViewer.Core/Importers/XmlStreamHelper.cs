using System;
using System.IO;
using System.IO.Compression;
using System.Threading;
using System.Xml.Linq;

namespace MdViewer.Core.Importers
{
    /// <summary>一次导入内的累计解压字节预算（默认 128MB），防止多条目合谋 zip 炸弹。</summary>
    public sealed class XmlSizeBudget
    {
        private long _usedBytes;

        public long MaxTotalBytes { get; }
        public long UsedBytes => Interlocked.Read(ref _usedBytes);

        public XmlSizeBudget(long maxTotalBytes = XmlStreamHelper.DefaultMaxTotalBytes)
        {
            MaxTotalBytes = maxTotalBytes;
        }

        public void EnsureCanAdd(long additionalBytes)
        {
            if (additionalBytes < 0 || UsedBytes + additionalBytes > MaxTotalBytes)
                throw TooLarge("文件内容过大或已损坏（XML 解压总量超过安全上限）。");
        }

        public void Add(long bytes)
        {
            long used = Interlocked.Add(ref _usedBytes, bytes);
            if (used > MaxTotalBytes)
                throw TooLarge("文件内容过大或已损坏（XML 解压总量超过安全上限）。");
        }

        internal static FriendlyException TooLarge(string message)
        {
            return new FriendlyException(message);
        }
    }

    /// <summary>
    /// OOXML 安全 XML 加载：按实际解压读出的字节限流，单条目与总累计双上限。
    /// 绝不把整个 ZipArchiveEntry 解压流无限制交给 XDocument.Load。
    /// </summary>
    public static class XmlStreamHelper
    {
        public const long DefaultMaxEntryBytes = 32L * 1024 * 1024;
        public const long DefaultMaxTotalBytes = 128L * 1024 * 1024;
        public const string TooLargeMessage = "文件内容过大或已损坏（解压后超出安全大小限制）。";

        public static XDocument LoadSafe(Stream stream, long maxBytes = DefaultMaxEntryBytes, XmlSizeBudget budget = null)
        {
            if (stream == null) throw new ArgumentNullException(nameof(stream));
            if (maxBytes <= 0) throw new ArgumentOutOfRangeException(nameof(maxBytes));

            using (var limited = new LimitedStream(stream, maxBytes, budget))
            {
                try
                {
                    return XDocument.Load(limited);
                }
                catch (FriendlyException)
                {
                    throw;
                }
                catch (Exception) when (limited.LimitExceeded)
                {
                    throw TooLargeException();
                }
            }
        }

        public static XDocument LoadSafe(ZipArchiveEntry entry, long maxBytes = DefaultMaxEntryBytes, XmlSizeBudget budget = null)
        {
            if (entry == null) throw new ArgumentNullException(nameof(entry));
            // 先用 zip 目录里的未压缩大小快速拦截（秒级失败、零解压），再以实际读取字节二次兜底
            if (entry.Length > maxBytes)
                throw TooLargeException();
            budget?.EnsureCanAdd(entry.Length);

            using (Stream s = entry.Open())
                return LoadSafe(s, maxBytes, budget);
        }

        private static FriendlyException TooLargeException()
        {
            return new FriendlyException(TooLargeMessage);
        }

        private sealed class LimitedStream : Stream
        {
            private readonly Stream _inner;
            private readonly long _maxBytes;
            private readonly XmlSizeBudget _budget;
            private long _read;

            public bool LimitExceeded { get; private set; }

            public LimitedStream(Stream inner, long maxBytes, XmlSizeBudget budget)
            {
                _inner = inner;
                _maxBytes = maxBytes;
                _budget = budget;
            }

            public override bool CanRead => true;
            public override bool CanSeek => false;
            public override bool CanWrite => false;
            public override long Length => throw new NotSupportedException();
            public override long Position
            {
                get => _read;
                set => throw new NotSupportedException();
            }

            public override int Read(byte[] buffer, int offset, int count)
            {
                int n = _inner.Read(buffer, offset, count);
                Record(n);
                return n;
            }

            public override int Read(Span<byte> buffer)
            {
                int n = _inner.Read(buffer);
                Record(n);
                return n;
            }

            private void Record(int n)
            {
                if (n <= 0) return;
                _read += n;
                if (_read > _maxBytes)
                {
                    LimitExceeded = true;
                    throw TooLargeException();
                }
                try
                {
                    _budget?.Add(n);
                }
                catch (FriendlyException)
                {
                    LimitExceeded = true;
                    throw;
                }
            }

            public override void Flush() { }
            public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
            public override void SetLength(long value) => throw new NotSupportedException();
            public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        }
    }
}
