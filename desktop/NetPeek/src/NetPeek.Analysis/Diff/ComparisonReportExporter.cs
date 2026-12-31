using System.Net;
using System.Text;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Diff;

/// <summary>
/// Exports ComparisonReportModel to self-contained HTML (XSS-escaped, filterable, UTF-8)
/// and Excel-friendly CSV (UTF-8 with BOM for clean Chinese display).
/// </summary>
public sealed class ComparisonReportExporter : IComparisonReportExporter
{
    public async Task ExportHtmlAsync(ComparisonReportModel report, string outputPath, CancellationToken cancellationToken = default)
    {
        var dir = Path.GetDirectoryName(Path.GetFullPath(outputPath));
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

        var sb = new StringBuilder(16_384);
        sb.AppendLine("<!DOCTYPE html>");
        sb.AppendLine("<html lang=\"zh-CN\"><head><meta charset=\"utf-8\" />");
        sb.AppendLine($"<title>NetPeek 差异报告 — {Enc(report.SourceA.DisplayName)} vs {Enc(report.SourceB.DisplayName)}</title>");
        sb.AppendLine("""
<style>
:root { --bg:#131518; --card:#191D22; --raised:#22272E; --line:#2A3038; --fg:#E8EDF2; --muted:#9CA6B2; --accent:#3B82F6; --add:#3FB97C; --rem:#E05252; --mod:#D99B26; --unk:#C084FC; }
* { box-sizing:border-box; }
body { margin:0; padding:24px; background:var(--bg); color:var(--fg); font-family:"Segoe UI","Microsoft YaHei UI",sans-serif; font-size:13px; line-height:1.5; }
h1 { margin:0 0 8px 0; font-size:20px; font-weight:600; }
.meta { color:var(--muted); font-family:"Cascadia Mono",Consolas,monospace; font-size:12px; margin-bottom:20px; }
.cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:12px; margin-bottom:20px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px 16px; }
.card .k { color:var(--muted); font-size:12px; }
.card .v { font-size:22px; font-weight:600; font-family:"Cascadia Mono",Consolas,monospace; margin-top:4px; }
.v.add { color:var(--add); } .v.rem { color:var(--rem); } .v.mod { color:var(--mod); } .v.unk { color:var(--unk); }
.toolbar { display:flex; gap:8px; margin-bottom:12px; flex-wrap:wrap; align-items:center; }
.toolbar input, .toolbar select { background:var(--raised); color:var(--fg); border:1px solid var(--line); border-radius:6px; padding:6px 10px; font-size:13px; }
table { width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--line); border-radius:8px; overflow:hidden; margin-bottom:24px; }
th, td { text-align:left; padding:8px 12px; border-bottom:1px solid var(--line); vertical-align:top; }
th { background:var(--raised); font-weight:600; color:var(--muted); font-size:12px; }
td.mono { font-family:"Cascadia Mono",Consolas,monospace; font-size:12px; word-break:break-all; }
.badge { display:inline-block; padding:2px 8px; border-radius:4px; font-size:11px; font-family:"Cascadia Mono",Consolas,monospace; font-weight:600; }
.b-Added { background:rgba(63,185,124,.18); color:var(--add); }
.b-Removed { background:rgba(224,82,82,.18); color:var(--rem); }
.b-Modified { background:rgba(217,155,38,.18); color:var(--mod); }
.b-Unknown { background:rgba(192,132,252,.22); color:var(--unk); }
.b-Unchanged { background:rgba(156,166,178,.15); color:var(--muted); }
.b-Heuristic { background:rgba(192,132,252,.18); color:var(--unk); border:1px solid rgba(192,132,252,.4); }
</style>
</head><body>
""");
        sb.AppendLine("<h1>NetPeek 程序集差异分析报告</h1>");
        sb.AppendLine("<div class=\"meta\">");
        sb.AppendLine($"<div>Source A: {Enc(report.SourceA.Path)}</div>");
        sb.AppendLine($"<div>Source B: {Enc(report.SourceB.Path)}</div>");
        sb.AppendLine($"<div>Session: {Enc(report.SessionId)} | Engine: {Enc(report.EngineVersion)} | Analysis: {Enc(report.AnalysisVersion)} | Time: {report.CreatedAtUtc:yyyy-MM-dd HH:mm:ss} UTC | ExitCode: {report.ExitCode} | Duration: {report.Summary.TotalDuration.TotalSeconds:F2}s</div>");
        sb.AppendLine("</div>");

        var s = report.Summary;
        sb.AppendLine("<div class=\"cards\">");
        AppendCard(sb, "配对程序集", s.TotalAssembliesPaired.ToString(), "");
        AppendCard(sb, "已修改", s.ModifiedAssemblies.ToString(), "mod");
        AppendCard(sb, "新增", s.AddedAssemblies.ToString(), "add");
        AppendCard(sb, "删除", s.RemovedAssemblies.ToString(), "rem");
        AppendCard(sb, "编译噪声", s.CompilationNoiseAssemblies.ToString(), "");
        AppendCard(sb, "未变化", s.UnchangedAssemblies.ToString(), "");
        AppendCard(sb, "未知 (Unknown)", s.UnknownAssemblies.ToString(), "unk");
        AppendCard(sb, "启发式判定", s.HeuristicCount.ToString(), "unk");
        AppendCard(sb, "失败项", s.FailureCount.ToString(), s.FailureCount > 0 ? "rem" : "");
        sb.AppendLine("</div>");

        sb.AppendLine("""
<div class="toolbar">
  <input id="q" type="text" placeholder="过滤程序集 / 类型 / 成员 / 描述..." oninput="filterRows()" style="min-width:280px" />
  <select id="typeSel" onchange="filterRows()">
    <option value="">全部差异类型</option>
    <option value="Modified">Modified</option>
    <option value="Added">Added</option>
    <option value="Removed">Removed</option>
    <option value="Unknown">Unknown</option>
  </select>
  <select id="catSel" onchange="filterRows()">
    <option value="">全部分类</option>
    <option value="IL">IL</option>
    <option value="Signature">Signature</option>
    <option value="Metadata">Metadata</option>
    <option value="Attribute">Attribute</option>
    <option value="Resource">Resource</option>
    <option value="Reference">Reference</option>
    <option value="CompilationNoise">CompilationNoise</option>
    <option value="Binary">Binary</option>
  </select>
</div>
""");

        sb.AppendLine("<table id=\"diffTable\"><thead><tr><th>差异</th><th>分类</th><th>置信度</th><th>程序集</th><th>类型</th><th>成员</th><th>变更说明</th><th>旧值 → 新值</th></tr></thead><tbody>");
        foreach (var asm in report.Assemblies)
        {
            foreach (var d in asm.Differences)
            {
                var confClass = d.Confidence is AnalysisConfidence.Heuristic or AnalysisConfidence.Unknown ? "b-Heuristic" : "b-Unchanged";
                var oldNew = string.IsNullOrEmpty(d.OldValue) && string.IsNullOrEmpty(d.NewValue)
                    ? "—"
                    : $"{Enc(d.OldValue ?? "∅")} → {Enc(d.NewValue ?? "∅")}";
                sb.AppendLine($"<tr data-type=\"{d.DifferenceType}\" data-cat=\"{d.ChangeCategory}\">");
                sb.AppendLine($"<td><span class=\"badge b-{d.DifferenceType}\">{d.DifferenceType}</span></td>");
                sb.AppendLine($"<td class=\"mono\">{d.ChangeCategory}</td>");
                sb.AppendLine($"<td><span class=\"badge {confClass}\">{d.Confidence}</span></td>");
                sb.AppendLine($"<td class=\"mono\">{Enc(d.AssemblyName)}</td>");
                sb.AppendLine($"<td class=\"mono\">{Enc(d.TypeFullName ?? "")}</td>");
                sb.AppendLine($"<td class=\"mono\">{Enc(d.MemberName ?? "")}</td>");
                sb.AppendLine($"<td>{Enc(d.ChangeDescription)}</td>");
                sb.AppendLine($"<td class=\"mono\">{oldNew}</td>");
                sb.AppendLine("</tr>");
            }
        }
        sb.AppendLine("</tbody></table>");

        if (report.Failures.Count > 0)
        {
            sb.AppendLine("<h2>失败与安全拦截清单</h2>");
            sb.AppendLine("<table><thead><tr><th>侧</th><th>错误码</th><th>相对路径</th><th>原因</th><th>可重试</th></tr></thead><tbody>");
            foreach (var f in report.Failures)
            {
                sb.AppendLine($"<tr><td>{Enc(f.SourceSide)}</td><td class=\"mono\">{Enc(f.ErrorCode)}</td><td class=\"mono\">{Enc(f.RelativePath)}</td><td>{Enc(f.Message)}</td><td>{(f.CanRetry ? "是" : "否")}</td></tr>");
            }
            sb.AppendLine("</tbody></table>");
        }

        sb.AppendLine("""
<script>
function filterRows(){
  var q = document.getElementById('q').value.toLowerCase();
  var t = document.getElementById('typeSel').value;
  var c = document.getElementById('catSel').value;
  var rows = document.querySelectorAll('#diffTable tbody tr');
  for (var i=0;i<rows.length;i++){
    var r = rows[i];
    var ok = (!t || r.dataset.type===t) && (!c || r.dataset.cat===c) && (!q || r.textContent.toLowerCase().indexOf(q)>=0);
    r.style.display = ok ? '' : 'none';
  }
}
</script>
</body></html>
""");

        await File.WriteAllTextAsync(outputPath, sb.ToString(), new UTF8Encoding(encoderShouldEmitUTF8Identifier: true), cancellationToken).ConfigureAwait(false);
    }

    public async Task ExportCsvAsync(ComparisonReportModel report, string outputPath, CancellationToken cancellationToken = default)
    {
        var dir = Path.GetDirectoryName(Path.GetFullPath(outputPath));
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

        var sb = new StringBuilder(8192);
        sb.AppendLine("RecordKind,DifferenceType,ChangeCategory,Confidence,AnalysisStatus,AssemblyName,RelativePathA,RelativePathB,TypeFullName,MemberName,MethodSignatureKey,Description,OldValue,NewValue,SessionId,SourceA,SourceB,EngineVersion,AnalysisVersion");

        foreach (var asm in report.Assemblies)
        {
            foreach (var d in asm.Differences)
            {
                sb.AppendLine(string.Join(",",
                    Csv("Difference"),
                    Csv(d.DifferenceType.ToString()),
                    Csv(d.ChangeCategory.ToString()),
                    Csv(d.Confidence.ToString()),
                    Csv(d.AnalysisStatus.ToString()),
                    Csv(d.AssemblyName),
                    Csv(d.RelativePathA),
                    Csv(d.RelativePathB),
                    Csv(d.TypeFullName),
                    Csv(d.MemberName),
                    Csv(d.MethodSignatureKey),
                    Csv(d.ChangeDescription),
                    Csv(d.OldValue),
                    Csv(d.NewValue),
                    Csv(report.SessionId),
                    Csv(report.SourceA.Path),
                    Csv(report.SourceB.Path),
                    Csv(report.EngineVersion),
                    Csv(report.AnalysisVersion)));
            }
        }

        foreach (var f in report.Failures)
        {
            sb.AppendLine(string.Join(",",
                Csv("Failure"),
                Csv("Unknown"),
                Csv(f.ErrorCode),
                Csv("Unknown"),
                Csv("Failed"),
                Csv(f.SourceSide),
                Csv(f.RelativePath),
                Csv(f.FullPath),
                Csv(""),
                Csv(""),
                Csv(""),
                Csv(f.Message),
                Csv(""),
                Csv(""),
                Csv(report.SessionId),
                Csv(report.SourceA.Path),
                Csv(report.SourceB.Path),
                Csv(report.EngineVersion),
                Csv(report.AnalysisVersion)));
        }

        await File.WriteAllTextAsync(outputPath, sb.ToString(), new UTF8Encoding(encoderShouldEmitUTF8Identifier: true), cancellationToken).ConfigureAwait(false);
    }

    private static void AppendCard(StringBuilder sb, string label, string value, string css)
        => sb.AppendLine($"<div class=\"card\"><div class=\"k\">{Enc(label)}</div><div class=\"v {css}\">{Enc(value)}</div></div>");

    private static string Enc(string s) => WebUtility.HtmlEncode(s);

    private static string Csv(string? value)
    {
        if (string.IsNullOrEmpty(value)) return "";
        if (value.Contains(',') || value.Contains('"') || value.Contains('\n') || value.Contains('\r'))
            return "\"" + value.Replace("\"", "\"\"") + "\"";
        return value;
    }
}
