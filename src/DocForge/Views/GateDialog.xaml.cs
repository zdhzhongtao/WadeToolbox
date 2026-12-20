using System.Windows;

namespace DocForge.Views
{
    public enum GateDecision
    {
        Cancel = 0,
        SanitizeAndExport = 1,
        ExemptAndExport = 2
    }

    public partial class GateDialog : Window
    {
        public GateDialog(int blockCount, int manualReviewCount)
        {
            InitializeComponent();
            TitleText.Text = $"发现 {blockCount} 项阻断级告警，已默认拦截导出";
            bool hasManual = manualReviewCount > 0;
            SummaryText.Text = hasManual
                ? $"其中包含 {manualReviewCount} 项需人工处理的阻断项（如 S-05 跨客户防串名/禁用词、超大文件截断或 Office 文档内命中）。自动脱敏不会盲目改写这些内容，如仍残留将继续拦截，建议先人工核对源文件。"
                : "包含密钥、令牌、连接串凭据或已升格的个人标识。选择「先一键脱敏再导出」可在内存中生成一致假名副本导出，源文件保持严格只读。";
            // 仅当存在可自动脱敏的阻断项时才启用“先一键脱敏再导出”
            SanitizeBtn.IsEnabled = blockCount > manualReviewCount;
            // 安全默认：打开对话框时焦点落在“取消导出”，避免误按回车放行
            Loaded += (sender, args) =>
            {
                if (blockCount > manualReviewCount) SanitizeBtn.Focus();
                else CancelBtn.Focus();
            };
        }

        public GateDecision Decision { get; private set; } = GateDecision.Cancel;

        public string ExemptionReason => (ReasonBox.Text ?? string.Empty).Trim();

        private void SanitizeBtn_Click(object sender, RoutedEventArgs e)
        {
            Decision = GateDecision.SanitizeAndExport;
            DialogResult = true;
        }

        private void ExemptBtn_Click(object sender, RoutedEventArgs e)
        {
            if (string.IsNullOrWhiteSpace(ReasonBox.Text))
            {
                MessageBox.Show(this, "请先填写豁免原因，以便审计追踪。", "需要豁免原因",
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                ReasonBox.Focus();
                return;
            }
            Decision = GateDecision.ExemptAndExport;
            DialogResult = true;
        }

        private void CancelBtn_Click(object sender, RoutedEventArgs e)
        {
            Decision = GateDecision.Cancel;
            DialogResult = false;
        }
    }
}
