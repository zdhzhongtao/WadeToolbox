using System.Globalization;
using System.Windows;
using System.Windows.Data;
using System.Windows.Media;
using NetPeek.Core.Models;

namespace NetPeek.App.Converters;

public enum TreeSymbolKind
{
    Assembly,
    NetModule,
    Folder,
    Reference,
    Resource,
    Namespace,
    Class,
    Interface,
    Struct,
    Enum,
    Delegate,
    Method,
    Constructor,
    Property,
    Field,
    Event,
    Warning
}

public sealed class SymbolToGeometryConverter : IValueConverter
{
    public object? Convert(object value, Type targetType, object parameter, CultureInfo culture)
    {
        if (value is not TreeSymbolKind kind) return null;
        string key = kind switch
        {
            TreeSymbolKind.Assembly => "Icon.Assembly",
            TreeSymbolKind.NetModule => "Icon.NetModule",
            TreeSymbolKind.Folder => "Icon.Folder",
            TreeSymbolKind.Reference => "Icon.Reference",
            TreeSymbolKind.Resource => "Icon.Resource",
            TreeSymbolKind.Namespace => "Icon.Namespace",
            TreeSymbolKind.Class => "Icon.Class",
            TreeSymbolKind.Interface => "Icon.Interface",
            TreeSymbolKind.Struct => "Icon.Struct",
            TreeSymbolKind.Enum => "Icon.Enum",
            TreeSymbolKind.Delegate => "Icon.Delegate",
            TreeSymbolKind.Method or TreeSymbolKind.Constructor => "Icon.Method",
            TreeSymbolKind.Property => "Icon.Property",
            TreeSymbolKind.Field => "Icon.Field",
            TreeSymbolKind.Event => "Icon.Event",
            TreeSymbolKind.Warning => "Icon.Warning",
            _ => "Icon.Class"
        };
        return Application.Current?.TryFindResource(key) as Geometry;
    }

    public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) => throw new NotSupportedException();
}

public sealed class DifferenceToBrushConverter : IValueConverter
{
    public object? Convert(object value, Type targetType, object parameter, CultureInfo culture)
    {
        bool isBg = string.Equals(parameter as string, "bg", StringComparison.OrdinalIgnoreCase);
        string key = value switch
        {
            DifferenceType.Added => isBg ? "Brush.Diff.AddedBg" : "Brush.Diff.Added",
            DifferenceType.Removed => isBg ? "Brush.Diff.RemovedBg" : "Brush.Diff.Removed",
            DifferenceType.Modified => isBg ? "Brush.Diff.ModifiedBg" : "Brush.Diff.Modified",
            DifferenceType.Unknown => isBg ? "Brush.Diff.UnknownBg" : "Brush.Diff.Unknown",
            ChangeCategory.CompilationNoise => isBg ? "Brush.Diff.NoiseBg" : "Brush.Diff.Noise",
            AnalysisConfidence.Heuristic or AnalysisConfidence.Unknown => isBg ? "Brush.Diff.UnknownBg" : "Brush.Diff.Unknown",
            _ => isBg ? "Brush.Surface.Raised" : "Brush.Text.Muted"
        };
        return Application.Current?.TryFindResource(key) as Brush ?? Brushes.Transparent;
    }

    public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) => throw new NotSupportedException();
}

public sealed class DiffLineKindToBrushConverter : IValueConverter
{
    public object? Convert(object value, Type targetType, object parameter, CultureInfo culture)
    {
        bool isStrip = string.Equals(parameter as string, "strip", StringComparison.OrdinalIgnoreCase);
        if (value is not DiffLineKind kind) return Brushes.Transparent;
        string? key = (kind, isStrip) switch
        {
            (DiffLineKind.Added, true) => "Brush.Diff.Added",
            (DiffLineKind.Added, false) => "Brush.Diff.AddedBg",
            (DiffLineKind.Removed, true) => "Brush.Diff.Removed",
            (DiffLineKind.Removed, false) => "Brush.Diff.RemovedBg",
            (DiffLineKind.Modified, true) => "Brush.Diff.Modified",
            (DiffLineKind.Modified, false) => "Brush.Diff.ModifiedBg",
            (DiffLineKind.Imaginary, false) => "Brush.Diff.ImaginaryBg",
            _ => null
        };
        if (key is null) return Brushes.Transparent;
        return Application.Current?.TryFindResource(key) as Brush ?? Brushes.Transparent;
    }

    public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) => throw new NotSupportedException();
}

public sealed class BoolToVisibilityConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, CultureInfo culture)
    {
        bool b = value is bool flag && flag;
        if (string.Equals(parameter as string, "invert", StringComparison.OrdinalIgnoreCase)) b = !b;
        return b ? Visibility.Visible : Visibility.Collapsed;
    }

    public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture)
        => value is Visibility v && v == Visibility.Visible;
}

public sealed class NullOrEmptyToVisibilityConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, CultureInfo culture)
    {
        bool hasContent = value switch
        {
            null => false,
            string s => !string.IsNullOrWhiteSpace(s),
            int n => n > 0,
            _ => true
        };
        if (string.Equals(parameter as string, "invert", StringComparison.OrdinalIgnoreCase)) hasContent = !hasContent;
        return hasContent ? Visibility.Visible : Visibility.Collapsed;
    }

    public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) => throw new NotSupportedException();
}
