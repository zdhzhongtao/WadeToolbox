using System.Collections.ObjectModel;
using CommunityToolkit.Mvvm.ComponentModel;
using NetPeek.App.Converters;
using NetPeek.Core.Models;

namespace NetPeek.App.ViewModels;

/// <summary>
/// Lazy-expanding tree node for virtualized Assembly Explorer.
/// Loading 500 assemblies materializes only top-level Assembly nodes until expanded.
/// </summary>
public sealed partial class AssemblyTreeNodeViewModel : ObservableObject
{
    private static readonly AssemblyTreeNodeViewModel DummySentinel = new("...", TreeSymbolKind.Folder, null, 0, isType: false, isHeader: false, breadcrumb: "", lazyLoader: null);

    private readonly Func<IEnumerable<AssemblyTreeNodeViewModel>>? _lazyLoader;
    private bool _childrenLoaded;

    [ObservableProperty] private bool _isExpanded;
    [ObservableProperty] private bool _isSelected;

    public string Title { get; }
    public string? SecondaryText { get; }
    public TreeSymbolKind SymbolKind { get; }
    public string? ModuleFilePath { get; }
    public int MetadataToken { get; }
    public bool IsTypeNode { get; }
    public bool IsAssemblyHeader { get; }
    public bool IsResourceNode { get; }
    public string? ResourceName { get; }
    public bool IsDecompilable => !string.IsNullOrEmpty(ModuleFilePath) && (IsAssemblyHeader || IsResourceNode || MetadataToken != 0);
    public string Breadcrumb { get; }
    public AssemblyModel? Assembly { get; init; }
    public TypeModel? TypeModel { get; init; }
    public ObservableCollection<AssemblyTreeNodeViewModel> Children { get; } = new();

    public AssemblyTreeNodeViewModel(
        string title,
        TreeSymbolKind symbolKind,
        string? moduleFilePath,
        int metadataToken,
        bool isType,
        bool isHeader,
        string breadcrumb,
        Func<IEnumerable<AssemblyTreeNodeViewModel>>? lazyLoader,
        string? secondaryText = null,
        bool isResource = false,
        string? resourceName = null)
    {
        Title = title;
        SecondaryText = secondaryText;
        SymbolKind = symbolKind;
        ModuleFilePath = moduleFilePath;
        MetadataToken = metadataToken;
        IsTypeNode = isType;
        IsAssemblyHeader = isHeader;
        IsResourceNode = isResource;
        ResourceName = resourceName;
        Breadcrumb = breadcrumb;
        _lazyLoader = lazyLoader;

        if (_lazyLoader is not null)
            Children.Add(DummySentinel);
    }

    partial void OnIsExpandedChanged(bool value)
    {
        if (value && !_childrenLoaded && _lazyLoader is not null)
        {
            _childrenLoaded = true;
            Children.Clear();
            foreach (var child in _lazyLoader())
                Children.Add(child);
        }
    }

    public static AssemblyTreeNodeViewModel FromAssembly(AssemblyModel asm, bool showCompilerGenerated)
    {
        string badge = asm.LoadStatus == AssemblyLoadStatus.Succeeded
            ? $"{asm.Version}" + (asm.TargetFramework is not null ? $" · {ShortFramework(asm.TargetFramework)}" : "")
            : asm.LoadStatus.ToString();

        var sym = asm.LoadStatus == AssemblyLoadStatus.Succeeded ? TreeSymbolKind.Assembly : TreeSymbolKind.Warning;
        return new AssemblyTreeNodeViewModel(
            asm.Name,
            sym,
            asm.LoadStatus == AssemblyLoadStatus.Succeeded ? asm.FilePath : null,
            0,
            isType: false,
            isHeader: asm.LoadStatus == AssemblyLoadStatus.Succeeded,
            breadcrumb: asm.Name,
            lazyLoader: asm.LoadStatus == AssemblyLoadStatus.Succeeded ? () => BuildAssemblyChildren(asm, showCompilerGenerated) : null,
            secondaryText: badge)
        {
            Assembly = asm
        };
    }

    private static IEnumerable<AssemblyTreeNodeViewModel> BuildAssemblyChildren(AssemblyModel asm, bool showCompilerGenerated)
    {
        // References folder
        yield return new AssemblyTreeNodeViewModel(
            "References", TreeSymbolKind.Folder, null, 0, false, false, $"{asm.Name} › References",
            () => asm.AssemblyReferences.Select(r =>
                new AssemblyTreeNodeViewModel(r.Name, TreeSymbolKind.Reference, null, 0, false, false,
                    $"{asm.Name} › References › {r.Name}", null, r.Version)),
            $"({asm.AssemblyReferences.Count})");

        // Resources folder
        if (asm.Resources.Count > 0)
        {
            yield return new AssemblyTreeNodeViewModel(
                "Resources", TreeSymbolKind.Folder, null, 0, false, false, $"{asm.Name} › Resources",
                () => asm.Resources.Select(r =>
                    new AssemblyTreeNodeViewModel(r.Name, TreeSymbolKind.Resource, asm.FilePath, 0, false, false,
                        $"{asm.Name} › Resources › {r.Name}", null, $"{r.Length:N0} B", isResource: true, resourceName: r.Name)),
                $"({asm.Resources.Count})");
        }

        // Multi-module notice if > 1 module
        if (asm.Modules.Count > 1)
        {
            yield return new AssemblyTreeNodeViewModel(
                "Modules", TreeSymbolKind.NetModule, null, 0, false, false, $"{asm.Name} › Modules",
                () => asm.Modules.Select(m =>
                    new AssemblyTreeNodeViewModel(
                        m.Name,
                        m.IsMissing ? TreeSymbolKind.Warning : TreeSymbolKind.NetModule,
                        m.IsMissing ? null : m.FilePath,
                        0, false, !m.IsMissing,
                        $"{asm.Name} › Modules › {m.Name}",
                        null,
                        m.IsMissing ? "MISSING" : $"{m.Types.Count} types")),
                $"({asm.Modules.Count})");
        }

        // Namespaces grouped across all loaded modules
        var allTypes = asm.AllTypes
            .Where(t => showCompilerGenerated || !t.IsCompilerGenerated)
            .GroupBy(t => string.IsNullOrEmpty(t.Namespace) ? "-" : t.Namespace, StringComparer.Ordinal)
            .OrderBy(g => g.Key, StringComparer.Ordinal);

        foreach (var nsGroup in allTypes)
        {
            var nsTypes = nsGroup.OrderBy(t => t.Name, StringComparer.Ordinal).ToList();
            var nsName = nsGroup.Key;
            yield return new AssemblyTreeNodeViewModel(
                nsName,
                TreeSymbolKind.Namespace,
                null, 0, false, false,
                $"{asm.Name} › {nsName}",
                () => nsTypes.Select(t => FromType(asm.Name, t, showCompilerGenerated)),
                $"({nsTypes.Count})");
        }
    }

    public static AssemblyTreeNodeViewModel FromType(string asmName, TypeModel type, bool showCompilerGenerated)
    {
        var kind = type.TypeKind switch
        {
            TypeKind.Interface => TreeSymbolKind.Interface,
            TypeKind.Struct => TreeSymbolKind.Struct,
            TypeKind.Enum => TreeSymbolKind.Enum,
            TypeKind.Delegate => TreeSymbolKind.Delegate,
            _ => TreeSymbolKind.Class
        };
        var crumb = string.IsNullOrEmpty(type.Namespace) ? $"{asmName} › {type.Name}" : $"{asmName} › {type.Namespace} › {type.Name}";
        bool hasMembers = type.Fields.Count > 0 || type.Properties.Count > 0 || type.Events.Count > 0 || type.Methods.Count > 0 || type.NestedTypes.Count > 0;

        return new AssemblyTreeNodeViewModel(
            type.Name,
            kind,
            type.ModuleFilePath,
            type.MetadataToken,
            isType: true,
            isHeader: false,
            breadcrumb: crumb,
            lazyLoader: hasMembers ? () => BuildTypeChildren(asmName, type, crumb, showCompilerGenerated) : null,
            secondaryText: type.TypeKind != TypeKind.Class ? type.TypeKind.ToString().ToLowerInvariant() : null)
        {
            TypeModel = type
        };
    }

    private static IEnumerable<AssemblyTreeNodeViewModel> BuildTypeChildren(string asmName, TypeModel type, string crumb, bool showCompilerGenerated)
    {
        foreach (var nested in type.NestedTypes.Where(n => showCompilerGenerated || !n.IsCompilerGenerated))
            yield return FromType(asmName, nested, showCompilerGenerated);

        foreach (var f in type.Fields.Where(f => showCompilerGenerated || !f.IsCompilerGenerated).OrderBy(f => f.Name, StringComparer.Ordinal))
            yield return new AssemblyTreeNodeViewModel(f.Name, TreeSymbolKind.Field, type.ModuleFilePath, f.MetadataToken, false, false, $"{crumb} › {f.Name}", null, ShortType(f.FieldType));

        foreach (var p in type.Properties.OrderBy(p => p.Name, StringComparer.Ordinal))
            yield return new AssemblyTreeNodeViewModel(p.Name, TreeSymbolKind.Property, type.ModuleFilePath, p.MetadataToken, false, false, $"{crumb} › {p.Name}", null, ShortType(p.PropertyType));

        foreach (var e in type.Events.OrderBy(e => e.Name, StringComparer.Ordinal))
            yield return new AssemblyTreeNodeViewModel(e.Name, TreeSymbolKind.Event, type.ModuleFilePath, e.MetadataToken, false, false, $"{crumb} › {e.Name}", null, ShortType(e.EventHandlerType));

        foreach (var m in type.Methods
                     .Where(m => showCompilerGenerated || !m.IsCompilerGenerated)
                     .OrderByDescending(m => m.IsConstructor)
                     .ThenBy(m => m.Name, StringComparer.Ordinal))
        {
            var paramPreview = string.Join(", ", m.Parameters.Select(p => ShortType(p.TypeFullName)));
            var display = $"{m.Name}({paramPreview})";
            yield return new AssemblyTreeNodeViewModel(
                display,
                m.IsConstructor ? TreeSymbolKind.Constructor : TreeSymbolKind.Method,
                type.ModuleFilePath,
                m.MetadataToken,
                false, false,
                $"{crumb} › {m.Name}",
                null,
                ShortType(m.ReturnType));
        }
    }

    private static string ShortType(string full)
    {
        if (string.IsNullOrEmpty(full)) return "";
        var clean = full;
        var bracketEnd = clean.LastIndexOf(']');
        if (bracketEnd >= 0 && bracketEnd + 1 < clean.Length) clean = clean[(bracketEnd + 1)..];
        var dot = clean.LastIndexOf('.');
        return dot >= 0 && dot + 1 < clean.Length ? clean[(dot + 1)..] : clean;
    }

    private static string ShortFramework(string tfm)
    {
        if (tfm.Contains(".NETCoreApp,Version=v", StringComparison.OrdinalIgnoreCase))
            return "net" + tfm[(tfm.LastIndexOf('v') + 1)..];
        if (tfm.Contains(".NETFramework,Version=v", StringComparison.OrdinalIgnoreCase))
            return "netfx" + tfm[(tfm.LastIndexOf('v') + 1)..];
        if (tfm.Contains(".NETStandard,Version=v", StringComparison.OrdinalIgnoreCase))
            return "netstandard" + tfm[(tfm.LastIndexOf('v') + 1)..];
        return tfm;
    }
}
