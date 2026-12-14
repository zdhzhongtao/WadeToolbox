using MdViewer.Core;

namespace MdViewer.Tests
{
    public class TextReplaceTests
    {
        [Fact]
        public void 全部替换统计次数并保留其它文本()
        {
            int count;
            string result = TextReplace.ReplaceAll("foo bar foo", "foo", "baz", matchCase: true, out count);

            Assert.Equal(2, count);
            Assert.Equal("baz bar baz", result);
        }

        [Fact]
        public void 默认忽略大小写()
        {
            int count;
            string result = TextReplace.ReplaceAll("Foo foo FOO", "foo", "x", matchCase: false, out count);

            Assert.Equal(3, count);
            Assert.Equal("x x x", result);
        }

        [Fact]
        public void 区分大小写时只匹配完全一致()
        {
            int count;
            string result = TextReplace.ReplaceAll("Foo foo FOO", "foo", "x", matchCase: true, out count);

            Assert.Equal(1, count);
            Assert.Equal("Foo x FOO", result);
        }

        [Fact]
        public void 没找到时原样返回且计数为零()
        {
            int count;
            string result = TextReplace.ReplaceAll("abc", "z", "x", true, out count);

            Assert.Equal(0, count);
            Assert.Equal("abc", result);
        }

        [Fact]
        public void 逐个替换从指定位置开始并返回命中位置()
        {
            int found;
            string first = TextReplace.ReplaceFirst("a1 a2 a3", "a", "A", true, 0, out found);
            Assert.Equal("A1 a2 a3", first);
            Assert.Equal(0, found);

            string second = TextReplace.ReplaceFirst(first, "a", "A", true, found + 1, out found);
            Assert.Equal("A1 A2 a3", second);
            Assert.Equal(3, found);

            string again = TextReplace.ReplaceFirst("abc", "z", "x", true, 0, out found);
            Assert.Equal("abc", again);
            Assert.Equal(-1, found);
        }
    }
}
