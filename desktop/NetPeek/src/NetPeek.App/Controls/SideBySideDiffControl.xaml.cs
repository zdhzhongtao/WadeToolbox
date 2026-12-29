using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace NetPeek.App.Controls;

public partial class SideBySideDiffControl : UserControl
{
    private bool _syncingScroll;

    public SideBySideDiffControl()
    {
        InitializeComponent();
    }

    private void LeftList_ScrollChanged(object sender, ScrollChangedEventArgs e)
    {
        SyncScroll(RightList, e);
    }

    private void RightList_ScrollChanged(object sender, ScrollChangedEventArgs e)
    {
        SyncScroll(LeftList, e);
    }

    private void SyncScroll(DependencyObject targetList, ScrollChangedEventArgs e)
    {
        if (_syncingScroll) return;
        if (Math.Abs(e.VerticalChange) < 0.01 && Math.Abs(e.HorizontalChange) < 0.01) return;

        var sv = FindScrollViewer(targetList);
        if (sv is null) return;

        _syncingScroll = true;
        try
        {
            if (Math.Abs(e.VerticalChange) >= 0.01) sv.ScrollToVerticalOffset(e.VerticalOffset);
            if (Math.Abs(e.HorizontalChange) >= 0.01) sv.ScrollToHorizontalOffset(e.HorizontalOffset);
        }
        finally
        {
            _syncingScroll = false;
        }
    }

    private static ScrollViewer? FindScrollViewer(DependencyObject root)
    {
        for (int i = 0; i < VisualTreeHelper.GetChildrenCount(root); i++)
        {
            var child = VisualTreeHelper.GetChild(root, i);
            if (child is ScrollViewer sv) return sv;
            var found = FindScrollViewer(child);
            if (found is not null) return found;
        }
        return null;
    }
}
