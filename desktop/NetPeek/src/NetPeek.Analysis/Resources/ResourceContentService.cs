using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Text;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Resources;

/// <summary>
/// Purely static embedded resource extractor, classifier (Image / Text / Binary hex preview),
/// and saver backed by System.Reflection.Metadata.
/// </summary>
public sealed class ResourceContentService : IResourceContentService
{
    private const int MaxTextPreviewBytes = 512 * 1024;
    private const int MaxHexPreviewBytes = 16 * 1024;

    private static readonly HashSet<string> TextExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".txt", ".xml", ".json", ".xaml", ".cs", ".config", ".css", ".html", ".htm", ".js", ".ts", ".sql", ".md", ".csv", ".yml", ".yaml", ".resx", ".xsd", ".svg"
    };

    private static readonly HashSet<string> ImageExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".ico"
    };

    public Task<ResourcePayload> ReadEmbeddedResourceAsync(
        string assemblyPath,
        string resourceName,
        CancellationToken cancellationToken = default)
        => Task.Run(() => ReadCore(assemblyPath, resourceName, cancellationToken), cancellationToken);

    public async Task SaveResourceAsync(
        string assemblyPath,
        string resourceName,
        string outputPath,
        CancellationToken cancellationToken = default)
    {
        var payload = await ReadEmbeddedResourceAsync(assemblyPath, resourceName, cancellationToken).ConfigureAwait(false);
        if (payload.Diagnostic is not null && payload.RawBytes.Length == 0)
            throw new InvalidOperationException(payload.Diagnostic);

        var dir = Path.GetDirectoryName(Path.GetFullPath(outputPath));
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        await File.WriteAllBytesAsync(outputPath, payload.RawBytes, cancellationToken).ConfigureAwait(false);
    }

    private static ResourcePayload ReadCore(string assemblyPath, string resourceName, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (!File.Exists(assemblyPath))
            return new ResourcePayload(resourceName, ResourceContentKind.Binary, 0, Array.Empty<byte>(), null, $"Assembly file not found: {assemblyPath}");

        using var fs = new FileStream(assemblyPath, FileMode.Open, FileAccess.Read, FileShare.Read);
        using var pe = new PEReader(fs, PEStreamOptions.Default);
        if (!pe.HasMetadata)
            return new ResourcePayload(resourceName, ResourceContentKind.Binary, 0, Array.Empty<byte>(), null, "Binary has no CLR metadata.");

        var mr = pe.GetMetadataReader();
        var resourcesDir = pe.PEHeaders.CorHeader?.ResourcesDirectory ?? default;

        foreach (var mrh in mr.ManifestResources)
        {
            var res = mr.GetManifestResource(mrh);
            if (!string.Equals(mr.GetString(res.Name), resourceName, StringComparison.Ordinal))
                continue;

            if (!res.Implementation.IsNil)
                return new ResourcePayload(resourceName, ResourceContentKind.Binary, 0, Array.Empty<byte>(), null, "Resource is linked externally, not embedded.");

            if (resourcesDir.Size == 0)
                return new ResourcePayload(resourceName, ResourceContentKind.Binary, 0, Array.Empty<byte>(), null, "CLR header has no resources directory.");

            var section = pe.GetSectionData(resourcesDir.RelativeVirtualAddress);
            var reader = section.GetReader((int)res.Offset, section.Length - (int)res.Offset);
            int byteLen = reader.ReadInt32();
            if (byteLen < 0 || byteLen > reader.RemainingBytes)
                return new ResourcePayload(resourceName, ResourceContentKind.Binary, 0, Array.Empty<byte>(), null, "Embedded resource length is corrupted.");

            var data = reader.ReadBytes(byteLen);
            var kind = Classify(resourceName, data);

            string? preview = kind switch
            {
                ResourceContentKind.Text => DecodeTextPreview(data),
                ResourceContentKind.Binary => BuildHexDump(data),
                _ => null
            };
            return new ResourcePayload(resourceName, kind, data.Length, data, preview);
        }

        return new ResourcePayload(resourceName, ResourceContentKind.Binary, 0, Array.Empty<byte>(), null, $"Resource '{resourceName}' not found.");
    }

    private static ResourceContentKind Classify(string name, byte[] data)
    {
        var ext = Path.GetExtension(name);
        if (ImageExtensions.Contains(ext) || IsImageMagic(data))
            return ResourceContentKind.Image;
        if (TextExtensions.Contains(ext) || LooksLikeUtf8Text(data))
            return ResourceContentKind.Text;
        return ResourceContentKind.Binary;
    }

    private static bool IsImageMagic(byte[] data)
    {
        if (data.Length < 8) return false;
        // PNG
        if (data[0] == 0x89 && data[1] == 0x50 && data[2] == 0x4E && data[3] == 0x47) return true;
        // JPEG
        if (data[0] == 0xFF && data[1] == 0xD8 && data[2] == 0xFF) return true;
        // GIF
        if (data[0] == (byte)'G' && data[1] == (byte)'I' && data[2] == (byte)'F' && data[3] == (byte)'8') return true;
        // BMP
        if (data[0] == (byte)'B' && data[1] == (byte)'M') return true;
        // ICO
        if (data[0] == 0 && data[1] == 0 && data[2] == 1 && data[3] == 0) return true;
        return false;
    }

    private static bool LooksLikeUtf8Text(byte[] data)
    {
        if (data.Length == 0) return true;
        int sampleLen = Math.Min(data.Length, 4096);
        int controlCount = 0;
        for (int i = 0; i < sampleLen; i++)
        {
            byte b = data[i];
            if (b == 0) return false;
            if (b < 0x20 && b is not (0x09 or 0x0A or 0x0D))
                controlCount++;
        }
        return controlCount <= sampleLen / 100;
    }

    private static string DecodeTextPreview(byte[] data)
    {
        int len = Math.Min(data.Length, MaxTextPreviewBytes);
        var text = Encoding.UTF8.GetString(data, 0, len);
        return data.Length > len
            ? text + $"\n\n... (preview truncated; total {data.Length:N0} bytes — click Save As to export full payload)"
            : text;
    }

    private static string BuildHexDump(byte[] data)
    {
        int len = Math.Min(data.Length, MaxHexPreviewBytes);
        var sb = new StringBuilder(len * 4);
        for (int i = 0; i < len; i += 16)
        {
            sb.Append($"{i:X8}  ");
            int lineLen = Math.Min(16, len - i);
            for (int j = 0; j < 16; j++)
            {
                if (j < lineLen) sb.Append($"{data[i + j]:X2} ");
                else sb.Append("   ");
                if (j == 7) sb.Append(' ');
            }
            sb.Append(" |");
            for (int j = 0; j < lineLen; j++)
            {
                byte b = data[i + j];
                sb.Append(b >= 0x20 && b <= 0x7E ? (char)b : '.');
            }
            sb.AppendLine("|");
        }
        if (data.Length > len)
            sb.AppendLine($"... ({data.Length:N0} bytes total; showing first {len:N0} bytes)");
        return sb.ToString();
    }
}
