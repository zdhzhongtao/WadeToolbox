using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using DocForge.Core.Docx;

namespace DocForge.Core.Config
{
    /// <summary>
    /// 模板管理器：内置 1 套通用简约脱敏模板，同时扫描 %APPDATA%\WadeToolbox\DocForge\templates\ 下的
    /// 用户本地 .dotx 模板（支持子目录 template.json + *.dotx 或平铺 *.dotx）。
    /// </summary>
    public static class TemplateStore
    {
        public static TemplateEntry CreateBuiltInDefault(byte[] dotxOverride = null, TemplateManifest manifestOverride = null)
        {
            var manifest = manifestOverride ?? new TemplateManifest
            {
                Id = "default",
                Name = "通用简约技术报告",
                Description = "内置脱敏通用模板，不含任何真实公司或客户 Logo，适合技术方案、架构说明与排障报告。",
                DotxFile = "default.dotx",
                AccentHex = "1E3A5F",
                SecondaryHex = "2563EB",
                HeadingFont = "Microsoft YaHei",
                BodyFont = "Microsoft YaHei",
                CodeFont = "Consolas",
                HeaderText = "{{title}}",
                FooterText = "{{project}} · 技术交付文档",
                ConfidentialLabel = "交付评审稿",
                CoverEyebrow = "TECHNICAL DELIVERY DOCUMENT",
                IncludeCover = true,
                IncludeToc = true
            };

            byte[] dotxBytes = dotxOverride != null && dotxOverride.Length > 0
                ? dotxOverride
                : DefaultTemplateBuilder.BuildDefaultDotx(manifest);

            return new TemplateEntry
            {
                Manifest = manifest,
                IsBuiltIn = true,
                BuiltInDotxBytes = dotxBytes
            };
        }

        public static List<TemplateEntry> LoadAll(string userTemplatesDir, TemplateEntry builtInDefault = null)
        {
            var list = new List<TemplateEntry> { builtInDefault ?? CreateBuiltInDefault() };
            if (string.IsNullOrWhiteSpace(userTemplatesDir) || !Directory.Exists(userTemplatesDir))
                return list;

            var seenIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { list[0].Manifest.Id };

            // 1. 子目录模板：templates/<id>/template.json + *.dotx
            foreach (var subDir in Directory.GetDirectories(userTemplatesDir).OrderBy(d => d, StringComparer.OrdinalIgnoreCase))
            {
                string manifestPath = Path.Combine(subDir, "template.json");
                string dotxPath = null;
                TemplateManifest manifest = null;

                if (File.Exists(manifestPath))
                {
                    try
                    {
                        string text = File.ReadAllText(manifestPath, Encoding.UTF8);
                        manifest = JsonSerializer.Deserialize(text, DocForgeJsonContext.Default.TemplateManifest);
                    }
                    catch (Exception ex)
                    {
                        AuditLog.Error("解析模板清单失败: " + manifestPath, ex);
                    }
                }

                if (manifest != null && !string.IsNullOrWhiteSpace(manifest.DotxFile))
                {
                    // 防止 template.json 的 DotxFile 路径穿越到模板目录之外
                    string candidate = Path.GetFullPath(Path.Combine(subDir, manifest.DotxFile));
                    string subFull = Path.GetFullPath(subDir);
                    bool inside = string.Equals(candidate, subFull, StringComparison.OrdinalIgnoreCase)
                        || candidate.StartsWith(subFull.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
                    if (inside && File.Exists(candidate)) dotxPath = candidate;
                    else if (!inside) AuditLog.Warn("模板清单 DotxFile 越界，已忽略: " + manifestPath);
                }

                if (dotxPath == null)
                {
                    dotxPath = Directory.GetFiles(subDir, "*.dotx").OrderBy(p => p, StringComparer.OrdinalIgnoreCase).FirstOrDefault();
                }

                if (dotxPath == null) continue;

                string folderId = Path.GetFileName(subDir);
                if (manifest == null)
                {
                    manifest = new TemplateManifest
                    {
                        Id = folderId,
                        Name = folderId,
                        Description = "从本地模板目录自动加载",
                        DotxFile = Path.GetFileName(dotxPath)
                    };
                }
                else
                {
                    if (string.IsNullOrWhiteSpace(manifest.Id)) manifest.Id = folderId;
                    if (string.IsNullOrWhiteSpace(manifest.Name)) manifest.Name = manifest.Id;
                    manifest.DotxFile = Path.GetFileName(dotxPath);
                }

                if (seenIds.Add(manifest.Id))
                {
                    list.Add(new TemplateEntry
                    {
                        Manifest = manifest,
                        DotxPath = dotxPath,
                        IsBuiltIn = false
                    });
                }
            }

            // 2. 平铺模板：templates/*.dotx
            foreach (var file in Directory.GetFiles(userTemplatesDir, "*.dotx").OrderBy(p => p, StringComparer.OrdinalIgnoreCase))
            {
                string id = Path.GetFileNameWithoutExtension(file);
                if (!seenIds.Add(id)) continue;

                list.Add(new TemplateEntry
                {
                    Manifest = new TemplateManifest
                    {
                        Id = id,
                        Name = id,
                        Description = "本地 .dotx 模板文件",
                        DotxFile = Path.GetFileName(file)
                    },
                    DotxPath = file,
                    IsBuiltIn = false
                });
            }

            return list;
        }

        public static TemplateEntry Resolve(string idOrPath, string userTemplatesDir, TemplateEntry builtInDefault = null)
        {
            if (string.IsNullOrWhiteSpace(idOrPath))
                return builtInDefault ?? CreateBuiltInDefault();

            if (File.Exists(idOrPath) && idOrPath.EndsWith(".dotx", StringComparison.OrdinalIgnoreCase))
            {
                string dir = Path.GetDirectoryName(idOrPath) ?? string.Empty;
                string manifestFile = Path.Combine(dir, "template.json");
                TemplateManifest manifest = null;
                if (File.Exists(manifestFile))
                {
                    try
                    {
                        manifest = JsonSerializer.Deserialize(
                            File.ReadAllText(manifestFile, Encoding.UTF8),
                            DocForgeJsonContext.Default.TemplateManifest);
                    }
                    catch { }
                }

                manifest ??= new TemplateManifest
                {
                    Id = Path.GetFileNameWithoutExtension(idOrPath),
                    Name = Path.GetFileNameWithoutExtension(idOrPath),
                    DotxFile = Path.GetFileName(idOrPath)
                };

                return new TemplateEntry
                {
                    Manifest = manifest,
                    DotxPath = Path.GetFullPath(idOrPath),
                    IsBuiltIn = false
                };
            }

            var all = LoadAll(userTemplatesDir, builtInDefault);
            return all.FirstOrDefault(t => string.Equals(t.Manifest.Id, idOrPath, StringComparison.OrdinalIgnoreCase))
                ?? all.FirstOrDefault(t => string.Equals(t.Manifest.Name, idOrPath, StringComparison.OrdinalIgnoreCase))
                ?? throw new FileNotFoundException("找不到指定模板（ID 或 .dotx 路径）：" + idOrPath);
        }

        public static byte[] ReadDotxBytes(TemplateEntry entry)
        {
            if (entry == null) throw new ArgumentNullException(nameof(entry));
            if (entry.BuiltInDotxBytes != null && entry.BuiltInDotxBytes.Length > 0)
                return entry.BuiltInDotxBytes;

            if (!string.IsNullOrWhiteSpace(entry.DotxPath) && File.Exists(entry.DotxPath))
                return File.ReadAllBytes(entry.DotxPath);

            return DefaultTemplateBuilder.BuildDefaultDotx(entry.Manifest ?? new TemplateManifest());
        }
    }
}
