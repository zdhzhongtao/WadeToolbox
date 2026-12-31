using System.Buffers.Binary;
using System.IO.Compression;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Security.Cryptography;
using System.Text;
using System.Xml.Linq;
using NetPeek.Analysis.IL;
using NetPeek.Analysis.Metadata;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Adapters.Dataverse;

/// <summary>
/// Isolated P6 Dataverse Plugin & Solution ZIP analyzer and comparator.
/// - Detects IPlugin, CodeActivity/NativeActivity, PluginBaseClass, and PluginHelper types statically
/// - Extracts compile-time constant Entity/Field/Message/OrgService/QueryExpression/FetchXML/Context usages
/// - Parses Dataverse Solution ZIPs (and pac solution unpack directories) directly without requiring pac.exe
/// - Maps well-known SdkMessageId GUIDs to readable names; unknown GUIDs remain explicitly marked Unknown
/// - Strictly redacts Secure/Unsecure Configurations (SHA-256 hash comparison only)
/// </summary>
public sealed class DataverseAnalyzer : IDataverseAnalyzer, IPlatformAdapter
{
    public string AdapterId => "dataverse";
    public string DisplayName => "Dataverse Plugin & Solution Analyzer";

    private readonly ISafeArchiveExtractor _archiveExtractor;
    private readonly IAssemblyComparisonEngine _comparisonEngine;

    private static readonly Dictionary<string, string> WellKnownSdkMessages = new(StringComparer.OrdinalIgnoreCase)
    {
        ["9ebdbb1b-ea3e-db11-86a7-000a3a5473e8"] = "Create",
        ["20bebb1b-ea3e-db11-86a7-000a3a5473e8"] = "Update",
        ["a1bdbb1b-ea3e-db11-86a7-000a3a5473e8"] = "Delete",
        ["3a2f175d-d34f-41ca-94f2-8ec927d1c9e9"] = "DeleteMultiple",
        ["1cbebb1b-ea3e-db11-86a7-000a3a5473e8"] = "SetState",
        ["1dbebb1b-ea3e-db11-86a7-000a3a5473e8"] = "SetStateDynamicEntity",
        ["f2bdbb1b-ea3e-db11-86a7-000a3a5473e8"] = "Retrieve",
        ["03bebb1b-ea3e-db11-86a7-000a3a5473e8"] = "RetrieveMultiple",
        ["7cbebb1b-ea3e-db11-86a7-000a3a5473e8"] = "Associate",
        ["7dbebb1b-ea3e-db11-86a7-000a3a5473e8"] = "Disassociate",
        ["44bdbb1b-ea3e-db11-86a7-000a3a5473e8"] = "Assign",
        ["b9bdbb1b-ea3e-db11-86a7-000a3a5473e8"] = "Merge",
        ["18bebb1b-ea3e-db11-86a7-000a3a5473e8"] = "GrantAccess",
        ["19bebb1b-ea3e-db11-86a7-000a3a5473e8"] = "ModifyAccess",
        ["1abebb1b-ea3e-db11-86a7-000a3a5473e8"] = "RevokeAccess",
        ["8ebdbb1b-ea3e-db11-86a7-000a3a5473e8"] = "Close",
        ["d6bdbb1b-ea3e-db11-86a7-000a3a5473e8"] = "Lose",
        ["10bebb1b-ea3e-db11-86a7-000a3a5473e8"] = "Win"
    };

    private static readonly HashSet<string> KnownOrgServiceMethods = new(StringComparer.Ordinal)
    {
        "Create", "Update", "Delete", "Retrieve", "RetrieveMultiple", "Execute", "Associate", "Disassociate"
    };

    private static readonly HashSet<string> KnownContextMembers = new(StringComparer.Ordinal)
    {
        "get_InputParameters", "get_OutputParameters", "get_PreEntityImages", "get_PostEntityImages",
        "get_MessageName", "get_PrimaryEntityName", "get_PrimaryEntityId", "get_Stage",
        "get_Mode", "get_Depth", "get_InitiatingUserId", "get_UserId", "get_OrganizationId"
    };

    public DataverseAnalyzer(
        ISafeArchiveExtractor archiveExtractor,
        IAssemblyComparisonEngine comparisonEngine)
    {
        _archiveExtractor = archiveExtractor;
        _comparisonEngine = comparisonEngine;
    }

    public bool CanHandle(string sourcePath, IReadOnlyList<AssemblyModel> assemblies)
    {
        if (Directory.Exists(sourcePath) &&
            (File.Exists(Path.Combine(sourcePath, "solution.xml")) ||
             File.Exists(Path.Combine(sourcePath, "customizations.xml"))))
            return true;

        if (File.Exists(sourcePath) && Path.GetExtension(sourcePath).Equals(".zip", StringComparison.OrdinalIgnoreCase))
        {
            try
            {
                using var zip = ZipFile.OpenRead(sourcePath);
                return zip.GetEntry("customizations.xml") is not null || zip.GetEntry("solution.xml") is not null;
            }
            catch { return false; }
        }

        return assemblies.Any(a => a.AssemblyReferences.Any(r =>
            r.Name.Equals("Microsoft.Xrm.Sdk", StringComparison.OrdinalIgnoreCase)));
    }

    public Task<IReadOnlyList<DataversePluginTypeInfo>> AnalyzePluginAssemblyAsync(
        string assemblyPath,
        CancellationToken cancellationToken = default)
        => Task.Run(() => AnalyzePluginAssemblyCore(assemblyPath, cancellationToken), cancellationToken);

    public async Task<DataverseSolutionModel> AnalyzeSolutionAsync(
        string solutionPathOrZip,
        ArchiveSecurityOptions? archiveOptions = null,
        bool keepExtractedFiles = false,
        CancellationToken cancellationToken = default)
    {
        var diagnostics = new List<ComparisonFailure>();
        string? solutionXmlText = null;
        string? customizationsXmlText = null;
        var extractedDlls = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

        ArchiveExtractionResult? tempExtraction = null;
        bool succeeded = false;
        try
        {
            if (Directory.Exists(solutionPathOrZip))
            {
                var solFile = Path.Combine(solutionPathOrZip, "solution.xml");
                var custFile = Path.Combine(solutionPathOrZip, "customizations.xml");
                if (File.Exists(solFile)) solutionXmlText = await File.ReadAllTextAsync(solFile, cancellationToken).ConfigureAwait(false);
                if (File.Exists(custFile)) customizationsXmlText = await File.ReadAllTextAsync(custFile, cancellationToken).ConfigureAwait(false);

                foreach (var dll in Directory.EnumerateFiles(solutionPathOrZip, "*.dll", SearchOption.AllDirectories))
                {
                    var rel = Path.GetRelativePath(solutionPathOrZip, dll).Replace('\\', '/');
                    extractedDlls[rel] = dll;
                }
            }
            else
            {
                // Read solution.xml and customizations.xml directly via bounded stream (never full unzip!)
                using (var fs = new FileStream(solutionPathOrZip, FileMode.Open, FileAccess.Read, FileShare.Read))
                using (var zip = new ZipArchive(fs, ZipArchiveMode.Read))
                {
                    solutionXmlText = ReadZipTextEntry(zip, "solution.xml", 32 * 1024 * 1024);
                    customizationsXmlText = ReadZipTextEntry(zip, "customizations.xml", 64 * 1024 * 1024);
                }

                tempExtraction = await _archiveExtractor.ExtractAssembliesAsync(solutionPathOrZip, archiveOptions, cancellationToken).ConfigureAwait(false);
                diagnostics.AddRange(tempExtraction.Failures);
                foreach (var e in tempExtraction.Entries)
                {
                    if (e.RelativePath.EndsWith(".dll", StringComparison.OrdinalIgnoreCase))
                        extractedDlls[e.RelativePath] = e.ExtractedFilePath;
                }
            }

            // Parse solution.xml
            string uniqueName = Path.GetFileNameWithoutExtension(solutionPathOrZip);
            string version = "Unknown";
            bool? isManaged = null;

            if (!string.IsNullOrEmpty(solutionXmlText))
            {
                try
                {
                    var doc = XDocument.Parse(solutionXmlText);
                    var manifest = doc.Descendants("SolutionManifest").FirstOrDefault();
                    if (manifest is not null)
                    {
                        uniqueName = manifest.Element("UniqueName")?.Value?.Trim() ?? uniqueName;
                        version = manifest.Element("Version")?.Value?.Trim() ?? version;
                        var mStr = manifest.Element("Managed")?.Value?.Trim();
                        if (mStr is "0" or "1") isManaged = mStr == "1";
                    }
                }
                catch (Exception ex)
                {
                    diagnostics.Add(new ComparisonFailure("Solution", "solution.xml", solutionPathOrZip, "XmlParseError", ex.Message, false));
                }
            }
            else
            {
                diagnostics.Add(new ComparisonFailure("Solution", "solution.xml", solutionPathOrZip, "MissingSolutionXml", "solution.xml not found in package.", false));
            }

            // Parse customizations.xml (PluginAssemblies, PluginTypes, Steps, Images)
            var pluginAssemblies = new List<DataversePluginAssemblyInfo>();
            var steps = new List<DataversePluginStepInfo>();

            if (!string.IsNullOrEmpty(customizationsXmlText))
            {
                try
                {
                    var doc = XDocument.Parse(customizationsXmlText);

                    foreach (var paElem in doc.Descendants("PluginAssembly"))
                    {
                        var fullName = paElem.Attribute("FullName")?.Value ?? "Unknown";
                        var asmId = NormalizeGuid(paElem.Attribute("PluginAssemblyId")?.Value);
                        var fileName = (paElem.Element("FileName")?.Value ?? "").Trim().TrimStart('/').Replace('\\', '/');
                        var iso = paElem.Element("IsolationMode")?.Value?.Trim();
                        var (asmName, asmVer) = ParseFullName(fullName);

                        var regTypes = paElem.Descendants("PluginType")
                            .Select(pt => pt.Attribute("AssemblyQualifiedName")?.Value ?? pt.Attribute("Name")?.Value ?? "Unknown")
                            .ToList();

                        string? matchedDll = ResolveDllPath(extractedDlls, fileName, asmName);
                        pluginAssemblies.Add(new DataversePluginAssemblyInfo(
                            asmId, fullName, asmName, asmVer, fileName, matchedDll, iso, regTypes));
                    }

                    foreach (var stepElem in doc.Descendants("SdkMessageProcessingStep"))
                    {
                        steps.Add(ParseStepElement(stepElem));
                    }
                }
                catch (Exception ex)
                {
                    diagnostics.Add(new ComparisonFailure("Solution", "customizations.xml", solutionPathOrZip, "XmlParseError", ex.Message, false));
                }
            }
            else
            {
                diagnostics.Add(new ComparisonFailure("Solution", "customizations.xml", solutionPathOrZip, "MissingCustomizationsXml", "customizations.xml not found in package.", false));
            }

            // Analyze every plugin DLL found in the solution
            var analyzedTypes = new List<DataversePluginTypeInfo>();
            foreach (var pa in pluginAssemblies)
            {
                if (pa.ExtractedFilePath is null || !File.Exists(pa.ExtractedFilePath)) continue;
                try
                {
                    var found = await AnalyzePluginAssemblyAsync(pa.ExtractedFilePath, cancellationToken).ConfigureAwait(false);
                    analyzedTypes.AddRange(found);
                }
                catch (Exception ex)
                {
                    diagnostics.Add(new ComparisonFailure("PluginAssembly", pa.RelativeFilePath, pa.ExtractedFilePath, "PluginAnalyzeError", ex.Message, true));
                }
            }

            // Fallback: if single DLLs exist without PluginAssembly XML declarations, still analyze them
            if (pluginAssemblies.Count == 0 && extractedDlls.Count > 0)
            {
                foreach (var (rel, full) in extractedDlls)
                {
                    var found = await AnalyzePluginAssemblyAsync(full, cancellationToken).ConfigureAwait(false);
                    analyzedTypes.AddRange(found);
                }
            }

            var result = new DataverseSolutionModel(
                solutionPathOrZip, uniqueName, version, isManaged,
                pluginAssemblies, analyzedTypes, steps, diagnostics,
                ExtractedWorkspaceDirectory: keepExtractedFiles ? tempExtraction?.WorkspaceDirectory : null);
            succeeded = true;
            return result;
        }
        finally
        {
            if (tempExtraction is not null && !(succeeded && keepExtractedFiles))
                await tempExtraction.DisposeAsync().ConfigureAwait(false);
        }
    }

    public async Task<DataverseArtifactExtractionResult> ExtractSolutionArtifactsAsync(
        string solutionPathOrZip,
        string outputDirectory,
        ArchiveSecurityOptions? archiveOptions = null,
        CancellationToken cancellationToken = default)
    {
        Directory.CreateDirectory(outputDirectory);
        var pluginOutDir = Path.Combine(outputDirectory, "PluginAssemblies");
        Directory.CreateDirectory(pluginOutDir);

        var diagnostics = new List<ComparisonFailure>();
        var extractedFiles = new List<string>();
        bool solXmlOk = false;
        bool custXmlOk = false;
        int dllCount = 0;

        if (Directory.Exists(solutionPathOrZip))
        {
            var solSrc = Path.Combine(solutionPathOrZip, "solution.xml");
            if (File.Exists(solSrc))
            {
                var solDest = Path.Combine(outputDirectory, "solution.xml");
                File.Copy(solSrc, solDest, overwrite: true);
                extractedFiles.Add(solDest);
                solXmlOk = true;
            }

            var custSrc = Path.Combine(solutionPathOrZip, "customizations.xml");
            if (File.Exists(custSrc))
            {
                var custDest = Path.Combine(outputDirectory, "customizations.xml");
                File.Copy(custSrc, custDest, overwrite: true);
                extractedFiles.Add(custDest);
                custXmlOk = true;
            }

            var usedNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var dll in Directory.EnumerateFiles(solutionPathOrZip, "*.dll", SearchOption.AllDirectories))
            {
                cancellationToken.ThrowIfCancellationRequested();
                var rel = Path.GetRelativePath(solutionPathOrZip, dll);
                var fileName = Path.GetFileName(dll);
                var dest = usedNames.Add(fileName)
                    ? Path.Combine(pluginOutDir, fileName)
                    : Path.Combine(pluginOutDir, rel);
                Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
                File.Copy(dll, dest, overwrite: true);
                extractedFiles.Add(dest);
                dllCount++;
            }

            return new DataverseArtifactExtractionResult(outputDirectory, dllCount, solXmlOk, custXmlOk, extractedFiles, diagnostics);
        }

        // ZIP package: bounded read for XML metadata + SafeArchiveExtractor for DLLs
        using (var fs = new FileStream(solutionPathOrZip, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (var zip = new ZipArchive(fs, ZipArchiveMode.Read))
        {
            var solText = ReadZipTextEntry(zip, "solution.xml", 32 * 1024 * 1024);
            if (solText is not null)
            {
                var solDest = Path.Combine(outputDirectory, "solution.xml");
                await File.WriteAllTextAsync(solDest, solText, Encoding.UTF8, cancellationToken).ConfigureAwait(false);
                extractedFiles.Add(solDest);
                solXmlOk = true;
            }

            var custText = ReadZipTextEntry(zip, "customizations.xml", 64 * 1024 * 1024);
            if (custText is not null)
            {
                var custDest = Path.Combine(outputDirectory, "customizations.xml");
                await File.WriteAllTextAsync(custDest, custText, Encoding.UTF8, cancellationToken).ConfigureAwait(false);
                extractedFiles.Add(custDest);
                custXmlOk = true;
            }
        }

        await using var tempExtraction = await _archiveExtractor.ExtractAssembliesAsync(
            solutionPathOrZip, archiveOptions, cancellationToken).ConfigureAwait(false);
        diagnostics.AddRange(tempExtraction.Failures);

        var seenFileNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var entry in tempExtraction.Entries)
        {
            cancellationToken.ThrowIfCancellationRequested();
            if (!entry.RelativePath.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)) continue;
            var fileName = Path.GetFileName(entry.ExtractedFilePath);
            var dest = seenFileNames.Add(fileName)
                ? Path.Combine(pluginOutDir, fileName)
                : Path.Combine(pluginOutDir, entry.RelativePath.Replace('/', Path.DirectorySeparatorChar));
            Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
            File.Copy(entry.ExtractedFilePath, dest, overwrite: true);
            extractedFiles.Add(dest);
            dllCount++;
        }

        return new DataverseArtifactExtractionResult(outputDirectory, dllCount, solXmlOk, custXmlOk, extractedFiles, diagnostics);
    }

    public async Task<DataverseSolutionComparisonReport> CompareSolutionsAsync(
        string solutionA,
        string solutionB,
        ComparisonOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        options ??= new ComparisonOptions();
        var modelA = await AnalyzeSolutionAsync(solutionA, options.ArchiveSecurity, keepExtractedFiles: false, cancellationToken).ConfigureAwait(false);
        var modelB = await AnalyzeSolutionAsync(solutionB, options.ArchiveSecurity, keepExtractedFiles: false, cancellationToken).ConfigureAwait(false);

        var codeReport = await _comparisonEngine.CompareAsync(
            ComparisonSource.FromPath(solutionA),
            ComparisonSource.FromPath(solutionB),
            options,
            progress: null,
            cancellationToken).ConfigureAwait(false);

        var stepDiffs = CompareSteps(modelA.Steps, modelB.Steps);

        bool anyFailure = codeReport.ExitCode == 2;
        bool anyUnknown = codeReport.ExitCode == 3 || stepDiffs.Any(d => d.Confidence == AnalysisConfidence.Unknown);
        bool anyChanges = codeReport.ExitCode == 1 || stepDiffs.Count > 0;

        int exitCode = anyFailure ? 2 : anyUnknown ? 3 : anyChanges ? 1 : 0;
        return new DataverseSolutionComparisonReport(modelA, modelB, codeReport, stepDiffs, exitCode);
    }

    private static List<DataverseStepDiffItem> CompareSteps(
        IReadOnlyList<DataversePluginStepInfo> stepsA,
        IReadOnlyList<DataversePluginStepInfo> stepsB)
    {
        var diffs = new List<DataverseStepDiffItem>();
        static string FallbackKey(DataversePluginStepInfo s) => $"{s.PluginTypeName}|{s.MessageName}|{s.PrimaryEntity}|{s.StageCode}";

        var mapA = stepsA.GroupBy(s => !string.IsNullOrEmpty(s.StepId) ? s.StepId : FallbackKey(s), StringComparer.OrdinalIgnoreCase)
            .ToDictionary(g => g.Key, g => g.First(), StringComparer.OrdinalIgnoreCase);
        var mapB = stepsB.GroupBy(s => !string.IsNullOrEmpty(s.StepId) ? s.StepId : FallbackKey(s), StringComparer.OrdinalIgnoreCase)
            .ToDictionary(g => g.Key, g => g.First(), StringComparer.OrdinalIgnoreCase);

        foreach (var (key, a) in mapA)
        {
            if (!mapB.TryGetValue(key, out var b))
            {
                diffs.Add(new DataverseStepDiffItem(DifferenceType.Removed, a.Name, a.PluginTypeName, "Step", a.Name, null, AnalysisConfidence.Exact));
                continue;
            }

            void Chk(string field, string? oldV, string? newV, AnalysisConfidence conf = AnalysisConfidence.Exact)
            {
                if (!string.Equals(oldV ?? "", newV ?? "", StringComparison.Ordinal))
                    diffs.Add(new DataverseStepDiffItem(DifferenceType.Modified, a.Name, a.PluginTypeName, field, oldV, newV, conf));
            }

            Chk("Message", a.MessageName, b.MessageName,
                a.Confidence == AnalysisConfidence.Unknown || b.Confidence == AnalysisConfidence.Unknown ? AnalysisConfidence.Unknown : AnalysisConfidence.Exact);
            Chk("PrimaryEntity", a.PrimaryEntity, b.PrimaryEntity);
            Chk("SecondaryEntity", a.SecondaryEntity, b.SecondaryEntity);
            Chk("Stage", $"{a.StageName} ({a.StageCode})", $"{b.StageName} ({b.StageCode})");
            Chk("Mode", $"{a.ModeName} ({a.ModeCode})", $"{b.ModeName} ({b.ModeCode})");
            Chk("Rank", a.Rank?.ToString(), b.Rank?.ToString());
            Chk("FilteringAttributes", string.Join(",", a.FilteringAttributes), string.Join(",", b.FilteringAttributes));
            Chk("EnabledState", a.EnabledState, b.EnabledState);
            Chk("UnsecureConfig", a.MaskedUnsecureConfig, b.MaskedUnsecureConfig);
            Chk("SecureConfig", a.MaskedSecureConfig, b.MaskedSecureConfig);

            var imgA = string.Join(";", a.Images.OrderBy(i => i.EntityAlias).Select(i => $"{i.ImageTypeName}:{i.EntityAlias}:[{string.Join(",", i.Attributes)}]"));
            var imgB = string.Join(";", b.Images.OrderBy(i => i.EntityAlias).Select(i => $"{i.ImageTypeName}:{i.EntityAlias}:[{string.Join(",", i.Attributes)}]"));
            Chk("Images", imgA, imgB);
        }

        foreach (var (key, b) in mapB)
        {
            if (!mapA.ContainsKey(key))
                diffs.Add(new DataverseStepDiffItem(DifferenceType.Added, b.Name, b.PluginTypeName, "Step", null, b.Name, AnalysisConfidence.Exact));
        }

        return diffs;
    }

    private static DataversePluginStepInfo ParseStepElement(XElement el)
    {
        var name = el.Attribute("Name")?.Value?.Trim() ?? "(Unnamed Step)";
        var stepId = NormalizeGuid(el.Attribute("SdkMessageProcessingStepId")?.Value);
        var pluginTypeName = el.Element("PluginTypeName")?.Value?.Trim() ?? "Unknown";
        var pluginTypeId = NormalizeGuid(el.Element("PluginTypeId")?.Value);
        var rawMsgName = el.Element("SdkMessageName")?.Value?.Trim() ?? "";
        var rawMsgId = NormalizeGuid(el.Element("SdkMessageId")?.Value);

        string messageName;
        var confidence = AnalysisConfidence.Exact;
        var diagnostics = new List<string>();

        if (!string.IsNullOrEmpty(rawMsgName))
        {
            messageName = rawMsgName;
        }
        else if (!string.IsNullOrEmpty(rawMsgId) && WellKnownSdkMessages.TryGetValue(rawMsgId, out var mappedMsg))
        {
            messageName = mappedMsg;
        }
        else if (!string.IsNullOrEmpty(rawMsgId))
        {
            messageName = $"Unknown ({rawMsgId})";
            confidence = AnalysisConfidence.Unknown;
            diagnostics.Add("Unrecognized SdkMessageId GUID; message name cannot be resolved statically.");
        }
        else
        {
            messageName = "Unknown";
            confidence = AnalysisConfidence.Unknown;
            diagnostics.Add("Both SdkMessageName and SdkMessageId are missing.");
        }

        var primaryEntityRaw = el.Element("PrimaryEntity")?.Value?.Trim();
        string primaryEntity;
        if (string.IsNullOrEmpty(primaryEntityRaw))
        {
            primaryEntity = "Unknown";
            confidence = AnalysisConfidence.Unknown;
            diagnostics.Add("PrimaryEntity is missing from step definition.");
        }
        else
        {
            primaryEntity = primaryEntityRaw;
        }

        var secondaryEntity = el.Element("SecondaryEntity")?.Value?.Trim() ?? "";

        int? stageCode = int.TryParse(el.Element("Stage")?.Value, out var st) ? st : null;
        string stageName = stageCode switch
        {
            10 => "PreValidation",
            20 => "PreOperation",
            30 => "MainOperation",
            40 => "PostOperation",
            _ => stageCode.HasValue ? $"Unknown ({stageCode})" : "Unknown"
        };

        int? modeCode = int.TryParse(el.Element("Mode")?.Value, out var md) ? md : null;
        string modeName = modeCode switch
        {
            0 => "Synchronous",
            1 => "Asynchronous",
            _ => modeCode.HasValue ? $"Unknown ({modeCode})" : "Unknown"
        };

        int? rank = int.TryParse(el.Element("Rank")?.Value, out var rk) ? rk : null;

        var filterRaw = el.Element("FilteringAttributes")?.Value?.Trim() ?? "";
        var filterAttrs = string.IsNullOrEmpty(filterRaw)
            ? Array.Empty<string>()
            : filterRaw.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
                       .OrderBy(x => x, StringComparer.OrdinalIgnoreCase).ToArray();

        var stateRaw = el.Element("StateCode")?.Value?.Trim();
        string enabledState;
        switch (stateRaw)
        {
            case "0":
                enabledState = "Enabled";
                break;
            case "1":
                enabledState = "Disabled";
                break;
            case null:
            case "":
                enabledState = "Unknown";
                confidence = AnalysisConfidence.Unknown;
                diagnostics.Add("StateCode is missing from step definition.");
                break;
            default:
                enabledState = $"Unknown ({stateRaw})";
                confidence = AnalysisConfidence.Unknown;
                diagnostics.Add($"StateCode '{stateRaw}' is unrecognized.");
                break;
        }

        string? diag = diagnostics.Count > 0 ? string.Join("; ", diagnostics) : null;

        // SECURITY: Only store SHA-256 fingerprint of configurations, NEVER plaintext!
        var unsecRaw = el.Element("Configuration")?.Value;
        bool hasUnsec = !string.IsNullOrEmpty(unsecRaw);
        string? unsecHash = hasUnsec ? HashText(unsecRaw!) : null;

        var secRaw = el.Element("SecureConfiguration")?.Value;
        bool hasSec = !string.IsNullOrEmpty(secRaw);
        string? secHash = hasSec ? HashText(secRaw!) : null;

        var images = new List<DataverseStepImageInfo>();
        foreach (var imgEl in el.Descendants("SdkMessageProcessingStepImage"))
        {
            var imgType = int.TryParse(imgEl.Element("ImageType")?.Value, out var it) ? it : -1;
            var imgTypeName = imgType switch
            {
                0 => "PreImage",
                1 => "PostImage",
                2 => "Both",
                _ => "Unknown"
            };
            var attrsRaw = imgEl.Element("Attributes")?.Value?.Trim() ?? "";
            var imgAttrs = string.IsNullOrEmpty(attrsRaw)
                ? Array.Empty<string>()
                : attrsRaw.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
                          .OrderBy(x => x, StringComparer.OrdinalIgnoreCase).ToArray();

            images.Add(new DataverseStepImageInfo(
                NormalizeGuid(imgEl.Element("SdkMessageProcessingStepImageId")?.Value),
                imgEl.Attribute("Name")?.Value?.Trim() ?? "(Image)",
                imgTypeName,
                imgEl.Element("EntityAlias")?.Value?.Trim() ?? "",
                imgEl.Element("MessagePropertyName")?.Value?.Trim() ?? "",
                imgAttrs));
        }

        return new DataversePluginStepInfo(
            stepId, name, pluginTypeName, pluginTypeId, messageName, rawMsgId,
            primaryEntity, secondaryEntity, stageCode, stageName, modeCode, modeName, rank,
            filterAttrs, enabledState, unsecHash, hasUnsec, secHash, hasSec, images, confidence, diag);
    }

    private static IReadOnlyList<DataversePluginTypeInfo> AnalyzePluginAssemblyCore(string assemblyPath, CancellationToken ct)
    {
        var results = new List<DataversePluginTypeInfo>();
        if (!File.Exists(assemblyPath)) return results;

        using var fs = new FileStream(assemblyPath, FileMode.Open, FileAccess.Read, FileShare.Read);
        using var pe = new PEReader(fs, PEStreamOptions.Default);
        if (!pe.HasMetadata) return results;
        var mr = pe.GetMetadataReader();
        var asmName = mr.IsAssembly ? mr.GetString(mr.GetAssemblyDefinition().Name) : Path.GetFileNameWithoutExtension(assemblyPath);

        // Pass 1: Collect type inheritance and implemented interfaces
        var typeInfoMap = new Dictionary<string, (TypeDefinitionHandle Handle, string? BaseType, List<string> Ifaces, bool IsAbstract)>(StringComparer.Ordinal);
        foreach (var th in mr.TypeDefinitions)
        {
            ct.ThrowIfCancellationRequested();
            var td = mr.GetTypeDefinition(th);
            var name = mr.GetString(td.Name);
            if (name == "<Module>" || name.StartsWith('<')) continue;
            var full = MetadataNameHelper.GetTypeDefFullName(mr, th);
            var baseT = td.BaseType.IsNil ? null : MetadataNameHelper.StripAssemblyPrefix(MetadataNameHelper.GetEntityFullName(mr, td.BaseType));
            var ifaces = new List<string>();
            foreach (var iih in td.GetInterfaceImplementations())
            {
                var ii = mr.GetInterfaceImplementation(iih);
                ifaces.Add(MetadataNameHelper.StripAssemblyPrefix(MetadataNameHelper.GetEntityFullName(mr, ii.Interface)));
            }
            typeInfoMap[full] = (th, baseT, ifaces, (td.Attributes & System.Reflection.TypeAttributes.Abstract) != 0);
        }

        // Resolve direct/transitive roles
        bool IsPluginType(string full, int depth = 0)
        {
            if (depth > 8 || !typeInfoMap.TryGetValue(full, out var info)) return false;
            if (info.Ifaces.Any(i => i is "Microsoft.Xrm.Sdk.IPlugin" || i.EndsWith(".IPlugin", StringComparison.Ordinal))) return true;
            return info.BaseType is not null && IsPluginType(info.BaseType, depth + 1);
        }

        bool IsCodeActivityType(string full, int depth = 0)
        {
            if (depth > 8 || !typeInfoMap.TryGetValue(full, out var info)) return false;
            if (info.BaseType is "System.Activities.CodeActivity" or "System.Activities.NativeActivity" or "System.Activities.Activity")
                return true;
            return info.BaseType is not null && IsCodeActivityType(info.BaseType, depth + 1);
        }

        var baseTypesUsedByPlugins = new HashSet<string>(StringComparer.Ordinal);
        foreach (var (full, info) in typeInfoMap)
        {
            if ((IsPluginType(full) || IsCodeActivityType(full)) && info.BaseType is not null && typeInfoMap.ContainsKey(info.BaseType))
                baseTypesUsedByPlugins.Add(info.BaseType);
        }

        // Pass 2: Extract role + static IL constants/calls for every non-compiler-generated type
        foreach (var (full, info) in typeInfoMap)
        {
            ct.ThrowIfCancellationRequested();
            DataversePluginRole role;
            if (info.IsAbstract && (IsPluginType(full) || IsCodeActivityType(full) || baseTypesUsedByPlugins.Contains(full)))
                role = DataversePluginRole.PluginBaseClass;
            else if (IsPluginType(full))
                role = DataversePluginRole.IPlugin;
            else if (IsCodeActivityType(full))
                role = DataversePluginRole.CodeActivity;
            else if (baseTypesUsedByPlugins.Contains(full))
                role = DataversePluginRole.PluginBaseClass;
            else
                role = DataversePluginRole.PluginHelper;

            var usages = ExtractStaticUsages(pe, mr, info.Handle, full);
            if (role == DataversePluginRole.PluginHelper && usages.Count == 0)
                continue; // Only surface helpers that actually touch Dataverse SDK / entities

            results.Add(new DataversePluginTypeInfo(
                full, asmName, assemblyPath, MetadataTokens.GetToken(info.Handle),
                role, info.BaseType, info.Ifaces, usages));
        }

        return results.OrderBy(r => r.Role).ThenBy(r => r.FullName, StringComparer.Ordinal).ToList();
    }

    private static IReadOnlyList<DataverseStaticUsage> ExtractStaticUsages(
        PEReader pe, MetadataReader mr, TypeDefinitionHandle th, string typeFullName)
    {
        var usages = new List<DataverseStaticUsage>();
        var dedup = new HashSet<(string Kind, string Value)>();
        var td = mr.GetTypeDefinition(th);

        void Add(string kind, string value, string methodName)
        {
            if (string.IsNullOrWhiteSpace(value)) return;
            var v = value.Length > 200 ? value[..200] + "..." : value;
            if (dedup.Add((kind, v)))
                usages.Add(new DataverseStaticUsage(kind, v, typeFullName, methodName));
        }

        foreach (var mh in td.GetMethods())
        {
            var md = mr.GetMethodDefinition(mh);
            if (md.RelativeVirtualAddress == 0) continue;
            var mName = mr.GetString(md.Name);

            try
            {
                var body = pe.GetMethodBody(md.RelativeVirtualAddress);
                var il = body.GetILBytes();
                if (il is null || il.Length == 0) continue;

                string? lastString = null;
                string? prevString = null;
                int messageNameContextWindow = 0;
                int pos = 0;
                while (pos < il.Length)
                {
                    ushort op = il[pos++];
                    if (op == 0xFE)
                    {
                        if (pos >= il.Length) break;
                        op = (ushort)(0xFE00 | il[pos++]);
                    }
                    int sz = Ecma335OpCodeTable.GetOperandSize(op, il, pos);
                    if (sz < 0 || pos + sz > il.Length) break;

                    bool refreshedMessageWindow = false;

                    if (op == 0x72 && sz == 4) // ldstr
                    {
                        int tok = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                        var s = mr.GetUserString(MetadataTokens.UserStringHandle(tok & 0x00FFFFFF));
                        prevString = lastString;
                        lastString = s;
                        if (s.Contains("<fetch", StringComparison.OrdinalIgnoreCase))
                            Add("FetchXml", s.Replace("\r", " ").Replace("\n", " "), mName);
                    }
                    else if (op is 0x28 or 0x6F or 0x73 && sz == 4) // call, callvirt, newobj
                    {
                        int tok = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                        var target = MetadataNameHelper.StripAssemblyPrefix(MetadataNameHelper.GetEntityFullName(mr, MetadataTokens.EntityHandle(tok)));

                        if (target.Contains("IOrganizationService::", StringComparison.Ordinal))
                        {
                            var idx = target.IndexOf("::", StringComparison.Ordinal) + 2;
                            var paren = target.IndexOf('(', idx);
                            var clean = paren > idx ? target[idx..paren] : target[idx..];
                            var tick = clean.IndexOf('`');
                            if (tick > 0) clean = clean[..tick];
                            if (KnownOrgServiceMethods.Contains(clean))
                                Add("OrganizationServiceCall", clean, mName);
                        }
                        else if (target.Contains("IPluginExecutionContext::", StringComparison.Ordinal) ||
                                 target.Contains("IExecutionContext::", StringComparison.Ordinal))
                        {
                            foreach (var cm in KnownContextMembers)
                            {
                                if (target.Contains("::" + cm, StringComparison.Ordinal))
                                {
                                    Add("ExecutionContextCall", cm.Replace("get_", ""), mName);
                                    if (cm == "get_MessageName")
                                    {
                                        messageNameContextWindow = 6;
                                        refreshedMessageWindow = true;
                                    }
                                }
                            }
                        }
                        else if (op == 0x73 && lastString is not null &&
                                 target.StartsWith("Microsoft.Xrm.Sdk.OrganizationRequest::.ctor", StringComparison.Ordinal))
                        {
                            if (LooksLikeMessageName(lastString))
                                Add("MessageName", lastString, mName);
                        }
                        else if (messageNameContextWindow > 0 && lastString is not null &&
                                 (target.StartsWith("System.String::Equals", StringComparison.Ordinal) ||
                                  target.StartsWith("System.String::op_Equality", StringComparison.Ordinal) ||
                                  target.StartsWith("System.String::op_Inequality", StringComparison.Ordinal)))
                        {
                            if (LooksLikeMessageName(lastString))
                                Add("MessageName", lastString, mName);
                        }
                        else if (lastString is not null || prevString is not null)
                        {
                            if (op == 0x73 && lastString is not null &&
                                (target.StartsWith("Microsoft.Xrm.Sdk.Entity::.ctor", StringComparison.Ordinal) ||
                                 target.StartsWith("Microsoft.Xrm.Sdk.EntityReference::.ctor", StringComparison.Ordinal)))
                            {
                                if (LooksLikeLogicalName(lastString)) Add("EntityLogicalName", lastString, mName);
                            }
                            else if (op == 0x73 && lastString is not null &&
                                     target.StartsWith("Microsoft.Xrm.Sdk.Query.QueryExpression::.ctor", StringComparison.Ordinal))
                            {
                                if (LooksLikeLogicalName(lastString)) Add("QueryExpression", lastString, mName);
                            }
                            else if (target.Contains("Microsoft.Xrm.Sdk.Entity::set_Item", StringComparison.Ordinal))
                            {
                                var fieldKey = prevString ?? lastString;
                                if (fieldKey is not null && LooksLikeLogicalName(fieldKey))
                                    Add("FieldLogicalName", fieldKey, mName);
                            }
                            else if (lastString is not null &&
                                     target.Contains("Microsoft.Xrm.Sdk.Entity::", StringComparison.Ordinal) &&
                                     (target.Contains("::get_Item", StringComparison.Ordinal) ||
                                      target.Contains("::Contains", StringComparison.Ordinal) ||
                                      target.Contains("::GetAttributeValue", StringComparison.Ordinal)))
                            {
                                if (LooksLikeLogicalName(lastString)) Add("FieldLogicalName", lastString, mName);
                            }
                        }
                        prevString = null;
                        lastString = null;
                    }
                    else if (op is not (0x00 or >= 0x15 and <= 0x1F))
                    {
                        prevString = null;
                        lastString = null;
                    }

                    if (!refreshedMessageWindow && messageNameContextWindow > 0)
                        messageNameContextWindow--;

                    pos += sz;
                }
            }
            catch { }
        }
        return usages;
    }

    private static bool LooksLikeLogicalName(string s)
    {
        if (s.Length is < 2 or > 80) return false;
        foreach (var ch in s)
        {
            if (!(char.IsAsciiLetterLower(ch) || char.IsAsciiDigit(ch) || ch == '_'))
                return false;
        }
        return char.IsAsciiLetterLower(s[0]);
    }

    private static bool LooksLikeMessageName(string s)
    {
        if (s.Length is < 2 or > 80) return false;
        foreach (var ch in s)
        {
            if (char.IsWhiteSpace(ch) || char.IsControl(ch))
                return false;
        }
        return true;
    }

    private static string? ReadZipTextEntry(ZipArchive zip, string entryName, int maxBytes)
    {
        var entry = zip.Entries.FirstOrDefault(e => e.FullName.Equals(entryName, StringComparison.OrdinalIgnoreCase));
        if (entry is null) return null;
        using var s = entry.Open();
        using var ms = new MemoryStream();
        var buf = new byte[16384];
        int read;
        long total = 0;
        while ((read = s.Read(buf, 0, buf.Length)) > 0)
        {
            total += read;
            if (total > maxBytes) throw new InvalidOperationException($"XML entry '{entryName}' exceeded safety limit.");
            ms.Write(buf, 0, read);
        }
        ms.Position = 0;
        using var sr = new StreamReader(ms, Encoding.UTF8, detectEncodingFromByteOrderMarks: true);
        return sr.ReadToEnd();
    }

    private static string? ResolveDllPath(Dictionary<string, string> dlls, string xmlFileName, string asmName)
    {
        if (!string.IsNullOrEmpty(xmlFileName) && dlls.TryGetValue(xmlFileName, out var exact))
            return exact;
        return dlls.Values.FirstOrDefault(p =>
            Path.GetFileNameWithoutExtension(p).Equals(asmName, StringComparison.OrdinalIgnoreCase));
    }

    private static (string Name, string Version) ParseFullName(string fullName)
    {
        var parts = fullName.Split(',', StringSplitOptions.TrimEntries);
        var name = parts.Length > 0 ? parts[0] : fullName;
        var ver = parts.FirstOrDefault(p => p.StartsWith("Version=", StringComparison.OrdinalIgnoreCase))?[8..] ?? "0.0.0.0";
        return (name, ver);
    }

    private static string NormalizeGuid(string? raw)
        => string.IsNullOrWhiteSpace(raw) ? "" : raw.Trim().Trim('{', '}').ToLowerInvariant();

    private static string HashText(string value)
        => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(value)));
}
