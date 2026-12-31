using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media.Imaging;
using Microsoft.Win32;
using NetPeek.Core.Models;

namespace NetPeek.App.Controls;

public partial class ResourceViewerControl : UserControl
{
    public static readonly DependencyProperty PayloadProperty =
        DependencyProperty.Register(nameof(Payload), typeof(ResourcePayload), typeof(ResourceViewerControl),
            new PropertyMetadata(null, OnPayloadChanged));

    public ResourcePayload? Payload
    {
        get => (ResourcePayload?)GetValue(PayloadProperty);
        set => SetValue(PayloadProperty, value);
    }

    public ResourceViewerControl()
    {
        InitializeComponent();
    }

    private static void OnPayloadChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        var ctrl = (ResourceViewerControl)d;
        var p = e.NewValue as ResourcePayload;
        ctrl.RenderPayload(p);
    }

    private void RenderPayload(ResourcePayload? payload)
    {
        if (payload is null)
        {
            ImageScroll.Visibility = Visibility.Collapsed;
            PreviewTextBox.Visibility = Visibility.Visible;
            PreviewTextBox.Text = "";
            return;
        }

        if (payload.Kind == ResourceContentKind.Image && payload.RawBytes.Length > 0)
        {
            try
            {
                using var ms = new MemoryStream(payload.RawBytes, writable: false);
                var bmp = new BitmapImage();
                bmp.BeginInit();
                bmp.CacheOption = BitmapCacheOption.OnLoad;
                bmp.StreamSource = ms;
                bmp.EndInit();
                bmp.Freeze();
                PreviewImage.Source = bmp;
                ImageScroll.Visibility = Visibility.Visible;
                PreviewTextBox.Visibility = Visibility.Collapsed;
                return;
            }
            catch
            {
                // Fall back to diagnostic text if image stream is invalid
            }
        }

        ImageScroll.Visibility = Visibility.Collapsed;
        PreviewTextBox.Visibility = Visibility.Visible;
        PreviewTextBox.Text = payload.Diagnostic is not null && string.IsNullOrEmpty(payload.TextPreview)
            ? payload.Diagnostic
            : (payload.TextPreview ?? "");
    }

    private void SaveResource_Click(object sender, RoutedEventArgs e)
    {
        if (Payload is null || Payload.RawBytes.Length == 0) return;
        var dlg = new SaveFileDialog
        {
            Title = "另存嵌入式资源",
            FileName = Payload.Name,
            Filter = "所有文件 (*.*)|*.*"
        };
        if (dlg.ShowDialog() == true)
        {
            try
            {
                File.WriteAllBytes(dlg.FileName, Payload.RawBytes);
            }
            catch (Exception ex)
            {
                MessageBox.Show(Window.GetWindow(this), $"保存资源失败：{ex.Message}", "NetPeek",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }
    }
}
