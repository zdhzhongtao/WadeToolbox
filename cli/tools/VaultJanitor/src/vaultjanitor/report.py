"""单文件离线 HTML 报告与 findings.json 生成器。"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .config import VaultConfig
from .scanner import ScanReportData
from .utils import atomic_write_json, atomic_write_text, now_stamp


def _safe_json_for_script(obj: Any) -> str:
    """转义嵌入 <script> 标签的 JSON，防止 </script> 注入与行分隔符错误。"""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (
        s.replace("</", "<\\/")
        .replace("<!--", "<\\u0021--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_html_report(data: dict[str, Any], page_size: int = 100) -> str:
    """生成完全自包含、零网络请求的单文件离线 HTML 报告。"""
    json_blob = _safe_json_for_script(data)
    vault_name = str(data.get("meta", {}).get("vault_name", "PersonalNote"))
    vault_name_html = html.escape(vault_name, quote=True)
    page_sz = max(10, int(page_size))

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vault Janitor 体检报告 — {vault_name_html}</title>
<style>
  :root {{
    --bg: #f4f6f8;
    --card: #ffffff;
    --text: #1c2430;
    --muted: #5d6b7a;
    --border: #dfe5ec;
    --accent: #1d5bd6;
    --accent-soft: #e9f0ff;
    --err: #c92a2a;
    --err-bg: #fff5f5;
    --warn: #b45309;
    --warn-bg: #fffbeb;
    --info: #0b7285;
    --info-bg: #e3fafc;
    --ok: #2b8a3e;
    --ok-bg: #ebfbee;
    --mono: "Cascadia Code", "Consolas", "Microsoft YaHei", monospace;
    --sans: "Segoe UI", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: var(--sans);
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }}
  header {{
    background: linear-gradient(120deg, #102a43 0%, #1d5bd6 100%);
    color: #fff;
    padding: 20px 28px;
  }}
  header h1 {{
    margin: 0 0 6px 0;
    font-size: 22px;
    font-weight: 600;
  }}
  header .sub {{
    font-size: 13px;
    opacity: 0.9;
    word-break: break-all;
  }}
  .container {{
    max-width: 1440px;
    margin: 0 auto;
    padding: 18px 24px 48px;
  }}
  .cards {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 12px;
    margin-bottom: 18px;
  }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
  }}
  .card .label {{ font-size: 12px; color: var(--muted); }}
  .card .value {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
  .card .hint {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}
  .layout {{
    display: grid;
    grid-template-columns: 270px 1fr;
    gap: 16px;
    align-items: start;
  }}
  @media (max-width: 960px) {{
    .layout {{ grid-template-columns: 1fr; }}
  }}
  nav.rules {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    position: sticky;
    top: 14px;
  }}
  nav.rules .nav-title {{
    padding: 12px 14px;
    font-weight: 600;
    font-size: 13px;
    background: #f8fafc;
    border-bottom: 1px solid var(--border);
  }}
  nav.rules button {{
    width: 100%;
    text-align: left;
    background: transparent;
    border: 0;
    border-bottom: 1px solid var(--border);
    padding: 10px 14px;
    cursor: pointer;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 13px;
    color: var(--text);
    font-family: inherit;
  }}
  nav.rules button:last-child {{ border-bottom: 0; }}
  nav.rules button:hover {{ background: #f1f5f9; }}
  nav.rules button.active {{
    background: var(--accent-soft);
    color: var(--accent);
    font-weight: 600;
  }}
  .badge {{
    display: inline-block;
    min-width: 28px;
    text-align: center;
    padding: 1px 7px;
    border-radius: 999px;
    font-size: 12px;
    background: #e9eef5;
    color: #334155;
    font-weight: 600;
  }}
  nav.rules button.active .badge {{
    background: var(--accent);
    color: #fff;
  }}
  main.panel {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 18px 20px;
    min-width: 0;
  }}
  .panel-head {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: baseline;
    gap: 10px;
    margin-bottom: 8px;
  }}
  .panel-head h2 {{ margin: 0; font-size: 18px; }}
  .desc {{ color: var(--muted); font-size: 13px; margin: 0 0 12px; }}
  .summary-pills {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 14px;
  }}
  .pill {{
    background: #f1f5f9;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
  }}
  .toolbar {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    margin-bottom: 12px;
  }}
  .toolbar input[type="search"], .toolbar select {{
    padding: 7px 10px;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: 13px;
    font-family: inherit;
    background: #fff;
  }}
  .toolbar input[type="search"] {{ flex: 1; min-width: 220px; }}
  .table-wrap {{ overflow-x: auto; }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }}
  th, td {{
    border-bottom: 1px solid var(--border);
    padding: 9px 10px;
    text-align: left;
    vertical-align: top;
  }}
  th {{
    background: #f8fafc;
    font-weight: 600;
    color: #334155;
    white-space: nowrap;
  }}
  td.path-cell {{
    font-family: var(--mono);
    font-size: 12px;
    word-break: break-all;
    max-width: 360px;
  }}
  td.msg-cell {{ max-width: 440px; word-break: break-word; }}
  .sev {{
    display: inline-block;
    padding: 2px 7px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 600;
    white-space: nowrap;
  }}
  .sev-error {{ color: var(--err); background: var(--err-bg); }}
  .sev-warn {{ color: var(--warn); background: var(--warn-bg); }}
  .sev-info {{ color: var(--info); background: var(--info-bg); }}
  .tag-auto {{ color: var(--ok); background: var(--ok-bg); padding: 2px 6px; border-radius: 4px; font-size: 11px; font-weight: 600; }}
  .tag-manual {{ color: #475569; background: #e2e8f0; padding: 2px 6px; border-radius: 4px; font-size: 11px; }}
  a.btn-open {{
    display: inline-block;
    padding: 4px 10px;
    border-radius: 6px;
    background: var(--accent);
    color: #fff;
    text-decoration: none;
    font-size: 12px;
    white-space: nowrap;
  }}
  a.btn-open:hover {{ background: #1749ad; }}
  .extra-list {{
    margin-top: 4px;
    font-size: 11px;
    color: var(--muted);
    font-family: var(--mono);
    word-break: break-all;
  }}
  .pager {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-top: 14px;
    gap: 10px;
    font-size: 13px;
  }}
  .pager button {{
    padding: 6px 12px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: #fff;
    cursor: pointer;
  }}
  .pager button:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  .meta-footer {{
    margin-top: 18px;
    font-size: 12px;
    color: var(--muted);
    border-top: 1px solid var(--border);
    padding-top: 12px;
  }}
  .dir-table {{
    margin-top: 12px;
    font-size: 12px;
  }}
  details {{ margin: 10px 0 14px; }}
  details summary {{ cursor: pointer; font-weight: 600; font-size: 13px; color: var(--accent); }}
</style>
</head>
<body>
<header>
  <h1>Vault Janitor 笔记库体检报告</h1>
  <div class="sub" id="header-sub"></div>
</header>
<div class="container">
  <section class="cards" id="kpi-cards"></section>
  <div class="layout">
    <nav class="rules" id="rule-nav">
      <div class="nav-title">检查规则（R-01 ~ R-11）</div>
    </nav>
    <main class="panel">
      <div class="panel-head">
        <h2 id="rule-title"></h2>
        <span class="badge" id="rule-count">0</span>
      </div>
      <p class="desc" id="rule-desc"></p>
      <div class="summary-pills" id="rule-summary"></div>
      <div id="rule-extra"></div>
      <div class="toolbar">
        <input type="search" id="search-input" placeholder="按路径、消息、标签或子类型搜索…">
        <select id="sev-filter">
          <option value="all">全部级别</option>
          <option value="error">错误 (error)</option>
          <option value="warn">警告 (warn)</option>
          <option value="info">提示 (info)</option>
        </select>
        <select id="mode-filter">
          <option value="all">全部处理方式</option>
          <option value="auto">可自动修复候选</option>
          <option value="manual">待人工判断</option>
        </select>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>级别</th>
              <th>子类型</th>
              <th>文件路径</th>
              <th>行</th>
              <th>说明与候选</th>
              <th>处理</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody id="findings-body"></tbody>
        </table>
      </div>
      <div class="pager">
        <span id="pager-info"></span>
        <div>
          <button id="prev-btn">上一页</button>
          <button id="next-btn">下一页</button>
        </div>
      </div>
      <div class="meta-footer" id="meta-footer"></div>
    </main>
  </div>
</div>
<script>
const REPORT = {json_blob};
const PAGE_SIZE = {page_sz};

const state = {{
  activeRuleId: (REPORT.rules && REPORT.rules[0] && REPORT.rules[0].rule_id) || "",
  page: 1,
  search: "",
  sev: "all",
  mode: "all",
}};

function esc(s) {{
  return String(s ?? "").replace(/[&<>"']/g, c => ({{
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }}[c]));
}}

function obsidianUrl(relPath) {{
  const vault = encodeURIComponent(REPORT.meta.vault_name || "PersonalNote");
  const file = String(relPath || "").replace(/\\\\/g, "/").split("/").map(encodeURIComponent).join("/");
  return `obsidian://open?vault=${{vault}}&file=${{file}}`;
}}

function renderHeaderAndKpis() {{
  const m = REPORT.meta || {{}};
  const s = Object.assign({{
    notes_count: 0, attachments_count: 0, html_count: 0, total_size_human: "-",
    total_files: 0, notes_by_zone: {{}}, note_cache_hits: 0, links_total: 0,
    hash_candidates_computed: 0, hash_candidates_cache_hits: 0, symlinks_skipped_count: 0
  }}, REPORT.stats || {{}});
  const rules = Array.isArray(REPORT.rules) ? REPORT.rules : [];
  const el = m.elapsed || {{}};
  document.getElementById("header-sub").textContent =
    `库路径：${{m.vault_path}} ｜ 扫描时间：${{m.scanned_at}} ｜ 总耗时：${{el.total_sec ?? "?"}}s ｜ 排除目录：${{(m.exclude_dirs || []).join(", ")}}`;

  const r03 = rules.find(r => r.rule_id === "R-03");
  const r05 = rules.find(r => r.rule_id === "R-05");
  const r01 = rules.find(r => r.rule_id === "R-01");
  const r06 = rules.find(r => r.rule_id === "R-06");
  const cards = [
    ["Markdown 笔记", s.notes_count.toLocaleString(), `分源：${{Object.entries(s.notes_by_zone || {{}}).slice(0,4).map(([k,v]) => k+":"+v).join(" ")}}`],
    ["附件数量", s.attachments_count.toLocaleString(), `剪藏 HTML：${{s.html_count.toLocaleString()}} 个`],
    ["库总大小", s.total_size_human, `共 ${{s.total_files.toLocaleString()}} 个文件`],
    ["扫描耗时", `${{el.total_sec ?? "?"}} s`, `笔记缓存命中 ${{s.note_cache_hits}}/${{s.notes_count}}`],
    ["断链/歧义 (R-01)", r01 ? r01.count.toLocaleString() : "-", `检查链接 ${{s.links_total.toLocaleString()}} 条`],
    ["孤儿附件 (R-03)", r03 && r03.summary ? r03.summary.orphan_count.toLocaleString() : "-", r03 && r03.summary ? r03.summary.orphan_size_human : ""],
    ["重复冗余 (R-05)", r05 && r05.summary ? r05.summary.duplicate_attachment_wasted_human : "-", r05 && r05.summary ? `跨源相似簇：${{r05.summary.cross_source_similar_clusters}}` : ""],
    ["空笔记/残篇 (R-06)", r06 ? r06.count.toLocaleString() : "-", r06 && r06.summary ? `可归档空项：${{r06.summary.auto_archive_f01_candidates}}` : ""],
  ];
  document.getElementById("kpi-cards").innerHTML = cards.map(([label, val, hint]) => `
    <div class="card">
      <div class="label">${{esc(label)}}</div>
      <div class="value">${{esc(val)}}</div>
      <div class="hint">${{esc(hint)}}</div>
    </div>
  `).join("");

  document.getElementById("meta-footer").textContent =
    `耗时明细：遍历 ${{el.walk_sec}}s · 笔记解析 ${{el.parse_notes_sec}}s · HTML 解析 ${{el.parse_html_sec}}s · 候选哈希 ${{el.hash_candidates_sec}}s（计算 ${{s.hash_candidates_computed}} / 命中缓存 ${{s.hash_candidates_cache_hits}}）· 写缓存 ${{el.save_cache_sec}}s · 链接解析 ${{el.resolve_links_sec}}s · 规则执行 ${{el.rules_sec}}s · 跳过符号链接 ${{s.symlinks_skipped_count}} 项 · 本报告完全离线，不含外部请求。`;
}}

function renderNav() {{
  const nav = document.getElementById("rule-nav");
  const buttons = (REPORT.rules || []).map(r => `
    <button data-rule="${{esc(r.rule_id)}}" class="${{r.rule_id === state.activeRuleId ? "active" : ""}}">
      <span>${{esc(r.rule_id)}} ${{esc(r.title)}}</span>
      <span class="badge">${{r.count.toLocaleString()}}</span>
    </button>
  `).join("");
  nav.innerHTML = `<div class="nav-title">检查规则（R-01 ~ R-11）</div>${{buttons}}`;
  nav.querySelectorAll("button").forEach(btn => {{
    btn.addEventListener("click", () => {{
      state.activeRuleId = btn.dataset.rule;
      state.page = 1;
      renderNav();
      renderActiveRule();
    }});
  }});
}}

function renderExtra(rule) {{
  const box = document.getElementById("rule-extra");
  if (rule.rule_id === "R-03" && rule.summary && (rule.summary.by_dir_top || []).length) {{
    const rows = rule.summary.by_dir_top.map(d =>
      `<tr><td class="path-cell">${{esc(d.dir)}}</td><td>${{d.count.toLocaleString()}}</td><td>${{esc(d.size_human)}}</td></tr>`
    ).join("");
    box.innerHTML = `<details><summary>展开孤儿附件目录空间分布（Top 30）</summary>
      <table class="dir-table"><thead><tr><th>目录</th><th>数量</th><th>占用空间</th></tr></thead><tbody>${{rows}}</tbody></table>
    </details>`;
    return;
  }}
  if (rule.rule_id === "R-08" && rule.summary && (rule.summary.top_tags || []).length) {{
    const pills = rule.summary.top_tags.map(t => `<span class="pill">#${{esc(t.tag)}} (${{t.count}})</span>`).join("");
    box.innerHTML = `<details><summary>展开高频标签（Top 30）</summary><div class="summary-pills" style="margin-top:8px">${{pills}}</div></details>`;
    return;
  }}
  box.innerHTML = "";
}}

function getFilteredFindings(rule) {{
  const q = state.search.trim().toLowerCase();
  return (rule.findings || []).filter(f => {{
    if (state.sev !== "all" && f.severity !== state.sev) return false;
    if (state.mode === "auto" && f.manual) return false;
    if (state.mode === "manual" && !f.manual) return false;
    if (q) {{
      const hay = `${{f.path}} ${{f.code}} ${{f.message}} ${{JSON.stringify(f.detail || {{}})}}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});
}}

function formatDetailHint(f) {{
  const d = f.detail || {{}};
  const parts = [];
  if (d.candidates && d.candidates.length) {{
    parts.push("候选: " + d.candidates.slice(0, 5).join(" | ") + (d.candidates.length > 5 ? ` …(+${{d.candidates.length - 5}})` : ""));
  }}
  if (d.paths && d.paths.length) {{
    parts.push("成员: " + d.paths.slice(0, 6).join(" | ") + (d.paths.length > 6 ? ` …(+${{d.paths.length - 6}})` : ""));
  }}
  if (d.unique_note_candidates && d.unique_note_candidates.length === 1) {{
    parts.push("唯一匹配建议: " + d.unique_note_candidates[0]);
  }}
  if (d.reasons && d.reasons.length) {{
    parts.push("原因: " + d.reasons.join("; "));
  }}
  if (d.variants) {{
    parts.push("变体计数: " + Object.entries(d.variants).map(([k, v]) => `${{k}}:${{v}}`).join(", "));
  }}
  return parts.length ? `<div class="extra-list">${{esc(parts.join("  "))}}</div>` : "";
}}

function renderActiveRule() {{
  const rule = (REPORT.rules || []).find(r => r.rule_id === state.activeRuleId);
  if (!rule) return;

  document.getElementById("rule-title").textContent = `${{rule.rule_id}} · ${{rule.title}}`;
  document.getElementById("rule-count").textContent = `${{(rule.count ?? 0).toLocaleString()}} 条`;
  document.getElementById("rule-desc").textContent = rule.description || "";

  const pills = Object.entries(rule.summary || {{}})
    .filter(([k, v]) => typeof v === "string" || typeof v === "number" || typeof v === "boolean")
    .map(([k, v]) => `<span class="pill">${{esc(k)}}: <b>${{esc(v)}}</b></span>`)
    .join("");
  document.getElementById("rule-summary").innerHTML = pills;
  renderExtra(rule);

  const filtered = getFilteredFindings(rule);
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  if (state.page > totalPages) state.page = totalPages;
  const start = (state.page - 1) * PAGE_SIZE;
  const slice = filtered.slice(start, start + PAGE_SIZE);

  const tbody = document.getElementById("findings-body");
  if (!slice.length) {{
    tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:#64748b;padding:26px;">当前筛选条件下无记录</td></tr>`;
  }} else {{
    tbody.innerHTML = slice.map(f => {{
      const sevCls = `sev sev-${{esc(f.severity)}}`;
      const modeTag = f.manual
        ? `<span class="tag-manual">待人工</span>`
        : `<span class="tag-auto">可修复候选</span>`;
      const btn = f.path
        ? `<a class="btn-open" href="${{esc(obsidianUrl(f.path))}}" title="在 Obsidian 中打开">打开</a>`
        : "";
      return `<tr>
        <td><span class="${{sevCls}}">${{esc(f.severity)}}</span></td>
        <td>${{esc(f.code)}}</td>
        <td class="path-cell">${{esc(f.path)}}</td>
        <td>${{f.line ?? "-"}}</td>
        <td class="msg-cell">${{esc(f.message)}}${{formatDetailHint(f)}}</td>
        <td>${{modeTag}}</td>
        <td>${{btn}}</td>
      </tr>`;
    }}).join("");
  }}

  document.getElementById("pager-info").textContent =
    `筛选后 ${{filtered.length.toLocaleString()}} 条 · 第 ${{state.page}} / ${{totalPages}} 页（每页 ${{PAGE_SIZE}} 条）`;
  document.getElementById("prev-btn").disabled = state.page <= 1;
  document.getElementById("next-btn").disabled = state.page >= totalPages;
}}

document.getElementById("search-input").addEventListener("input", e => {{
  state.search = e.target.value;
  state.page = 1;
  renderActiveRule();
}});
document.getElementById("sev-filter").addEventListener("change", e => {{
  state.sev = e.target.value;
  state.page = 1;
  renderActiveRule();
}});
document.getElementById("mode-filter").addEventListener("change", e => {{
  state.mode = e.target.value;
  state.page = 1;
  renderActiveRule();
}});
document.getElementById("prev-btn").addEventListener("click", () => {{
  if (state.page > 1) {{ state.page--; renderActiveRule(); }}
}});
document.getElementById("next-btn").addEventListener("click", () => {{
  state.page++; renderActiveRule();
}});

renderHeaderAndKpis();
renderNav();
renderActiveRule();
</script>
</body>
</html>
"""


def write_reports(
    cfg: VaultConfig,
    scan_data: ScanReportData,
    *,
    out_dir: Path | None = None,
) -> tuple[Path, Path, Path]:
    """写出 findings.json 与单文件 index.html，返回 (report_dir, html_path, json_path)。"""
    target_dir = out_dir if out_dir else (cfg.reports_dir / now_stamp())
    target_dir.mkdir(parents=True, exist_ok=True)
    payload = scan_data.to_json_dict()

    json_path = target_dir / "findings.json"
    html_path = target_dir / "index.html"
    atomic_write_json(json_path, payload)
    atomic_write_text(html_path, render_html_report(payload, page_size=cfg.report_page_size))
    return target_dir, html_path, json_path


def write_reports_from_json(
    cfg: VaultConfig,
    findings_json_path: Path,
    *,
    out_dir: Path | None = None,
) -> tuple[Path, Path, Path]:
    """基于已有的 findings.json 重新渲染 HTML 报告（不重扫库）。"""
    with findings_json_path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)
    target_dir = out_dir if out_dir else findings_json_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    html_path = target_dir / "index.html"
    out_json = target_dir / "findings.json"
    if out_json.resolve() != findings_json_path.resolve():
        atomic_write_json(out_json, payload)
    atomic_write_text(html_path, render_html_report(payload, page_size=cfg.report_page_size))
    return target_dir, html_path, out_json


def find_latest_findings_json(cfg: VaultConfig) -> Path | None:
    if not cfg.reports_dir.is_dir():
        return None
    dirs = [d for d in cfg.reports_dir.iterdir() if d.is_dir() and (d / "findings.json").is_file()]
    if not dirs:
        return None
    dirs.sort(key=lambda d: d.name, reverse=True)
    return dirs[0] / "findings.json"
