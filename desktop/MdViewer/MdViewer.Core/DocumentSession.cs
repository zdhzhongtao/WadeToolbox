using System;

namespace MdViewer.Core
{
    /// <summary>
    /// 当前打开文档的会话状态。以前这些字段散在 MainWindow 的 16 个 partial 里，
    /// 任何一个 partial 都能直接改；现在集中到一个可单测的状态对象，MainWindow 只做转发。
    ///
    /// 不引用 WPF，也不负责渲染 —— 只保存「哪篇文档、什么模式、有没有未保存改动、阅读位置」。
    /// </summary>
    public sealed class DocumentSession
    {
        public string Path { get; set; }
        public string Text { get; set; } = string.Empty;
        public string Kind { get; set; } = "markdown";
        public string Mode { get; set; } = "read";

        public string DraftId { get; set; }
        public bool EditDirty { get; set; }
        public bool EditRenderAllowed { get; set; }

        public int DocSeq { get; set; }
        public string DocId { get; set; }
        public string DocHost { get; set; }
        public RenderedMarkdown Doc { get; set; }

        public EpubDocument Epub { get; set; }
        public string EpubHost { get; set; }

        public int OpenSeq { get; set; }
        public bool Busy { get; set; }
        public bool RestorePending { get; set; }
        public double RestoreRatio { get; set; }
        public double RestoreY { get; set; }
        public int RestoreSourceLine { get; set; } = -1;
        public double RestoreSourceLineOffset { get; set; }
        public double LiveRatio { get; set; }

        /// <summary>是不是尚未存盘的新建空白草稿（Ctrl+N）。</summary>
        public bool IsUntitled { get; set; }

        public bool HasDocument
        {
            get { return !string.IsNullOrEmpty(Path) || IsUntitled; }
        }

        public bool IsEditing
        {
            get { return Mode == "split" || Mode == "ir"; }
        }

        /// <summary>回到欢迎页：文档、草稿、编辑脏标记、虚拟域名全部作废。</summary>
        public void ResetForWelcome()
        {
            Path = null;
            Text = string.Empty;
            Kind = "markdown";
            Mode = "read";
            IsUntitled = false;
            DraftId = null;
            EditDirty = false;
            EditRenderAllowed = false;
            DocId = null;
            DocHost = null;
            Doc = null;
            Epub = null;
            EpubHost = null;
            Busy = false;
            RestorePending = false;
            RestoreRatio = 0;
            RestoreY = 0;
            RestoreSourceLine = -1;
            RestoreSourceLineOffset = 0;
            LiveRatio = 0;
        }
    }
}
