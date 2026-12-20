using MdViewer.Core;

namespace MdViewer.Tests
{
    public class DocumentSessionTests
    {
        [Fact]
        public void 阅读态不算编辑()
        {
            var session = new DocumentSession { Path = @"C:\a.md", Mode = "read" };
            Assert.True(session.HasDocument);
            Assert.False(session.IsEditing);
        }

        [Fact]
        public void 分屏和即时渲染都算编辑()
        {
            Assert.True(new DocumentSession { Mode = "split" }.IsEditing);
            Assert.True(new DocumentSession { Mode = "ir" }.IsEditing);
        }

        [Fact]
        public void 回欢迎页把会话状态全部作废()
        {
            var session = new DocumentSession
            {
                Path = @"C:\a.md",
                Text = "# 标题",
                Kind = "epub",
                Mode = "ir",
                DraftId = "draft-1",
                EditDirty = true,
                EditRenderAllowed = true,
                DocId = "doc-1",
                DocHost = "md1.local",
                Epub = new EpubDocument(),
                EpubHost = "epub1.local",
                Busy = true,
                RestorePending = true,
                RestoreRatio = 0.5,
                LiveRatio = 0.4
            };

            session.ResetForWelcome();

            Assert.False(session.HasDocument);
            Assert.Null(session.Path);
            Assert.Equal(string.Empty, session.Text);
            Assert.Equal("markdown", session.Kind);
            Assert.Equal("read", session.Mode);
            Assert.False(session.IsEditing);
            Assert.Null(session.DraftId);
            Assert.False(session.EditDirty);
            Assert.False(session.Busy);
            Assert.Null(session.Doc);
            Assert.Null(session.Epub);
            Assert.False(session.RestorePending);
            Assert.Equal(0, session.LiveRatio);
        }
    }
}
