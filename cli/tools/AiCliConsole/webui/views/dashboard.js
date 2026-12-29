// AI CLI 控制台页面视图（沙箱 iframe）：
// 根据宿主传入的 msg.view 渲染单个聚焦页面：
//   "agents" — Agent 工作台（默认首页：卡片快切 + 基准同步 + 默认账号重置）
//   "keys"   — Key 档案列表页（经典 List → 跳转 新增/编辑 表单 + 行内切换/启停/删除）
//   "models" — 模型管理列表页（按 Agent 筛选 + 跳转添加/移除 + 自动同步 + 切换使用）
//   "usage"  — 用量与报表页（KPI + 每日柱状图 + 构成分析 + HTML/CSV 报表 + 配置单价）
// 安全约定：纯 DOM 节点构建（无 raw HTML 注入），零外部网络引用。

const root = document.getElementById("view-root");
const styleEl = document.createElement("style");
styleEl.textContent = `
  :root {
    --viz-total: #257de0;
    --viz-input: #3b82f6;
    --viz-cache-read: #10b981;
    --viz-cache-write: #f59e0b;
    --viz-output: #8b5cf6;
    --viz-avg: #94a3b8;
    --viz-grid: #e2e8f0;
    --viz-axis: #64748b;
    --viz-tooltip-bg: #0f172a;
    --viz-tooltip-text: #f8fafc;
  }
  :root[data-theme="dark"] {
    --viz-total: #3898ff;
    --viz-input: #60a5fa;
    --viz-cache-read: #34d399;
    --viz-cache-write: #fbbf24;
    --viz-output: #a78bfa;
    --viz-avg: #64748b;
    --viz-grid: #243247;
    --viz-axis: #94a3b8;
    --viz-tooltip-bg: #1e293b;
    --viz-tooltip-text: #f1f5f9;
  }
  * { box-sizing: border-box; }
  body { font-family: var(--font-sans); font-size: 13px; line-height: 1.5; color: var(--text-primary); }
  .page { display: flex; flex-direction: column; gap: 14px; }
  .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .row-between { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
  .grow { flex: 1 1 0; min-width: 0; }

  /* Buttons & Inputs */
  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 5px;
    height: 30px; padding: 0 12px; border-radius: var(--radius-md);
    border: 1px solid var(--border-strong); background: var(--bg-surface);
    color: var(--text-primary); font: inherit; font-size: 12.5px; font-weight: 500;
    cursor: pointer; white-space: nowrap;
    transition: background 130ms ease, border-color 130ms ease, opacity 130ms ease;
  }
  .btn:hover:not(:disabled) { background: var(--bg-hover); }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn.sm { height: 28px; padding: 0 10px; font-size: 12px; }
  .btn.xs { height: 25px; padding: 0 7px; font-size: 11.5px; }
  .btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  .btn.primary:hover:not(:disabled) { background: var(--accent-hover); border-color: var(--accent-hover); }
  .btn.ghost { border-color: transparent; background: transparent; color: var(--text-secondary); }
  .btn.ghost:hover:not(:disabled) { background: var(--bg-subtle); color: var(--text-primary); }
  .btn.danger-ghost { border-color: transparent; background: transparent; color: var(--danger); }
  .btn.danger-ghost:hover:not(:disabled) { background: var(--danger-soft); border-color: var(--danger-border); }

  .input, .select {
    height: 30px; padding: 0 9px; border-radius: var(--radius-md);
    border: 1px solid var(--border-strong); background: var(--bg-surface);
    color: var(--text-primary); font: inherit; font-size: 12.5px;
    outline: none; min-width: 0;
  }
  .input:focus, .select:focus { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); }
  .select { cursor: pointer; }
  .input.sm, .select.sm { height: 28px; font-size: 12px; padding: 0 8px; }
  .mono { font-family: var(--font-mono); font-size: 12px; }
  .muted { color: var(--text-muted); }
  .small { font-size: 11.5px; }

  .seg {
    display: inline-flex; padding: 2px; border-radius: var(--radius-md);
    background: var(--bg-subtle); border: 1px solid var(--border-subtle); gap: 2px; flex-wrap: wrap;
  }
  .seg-btn {
    border: none; background: transparent; color: var(--text-secondary);
    padding: 4px 10px; border-radius: var(--radius-sm); font: inherit; font-size: 12px;
    cursor: pointer; white-space: nowrap;
    transition: background 120ms ease, color 120ms ease;
  }
  .seg-btn:hover { color: var(--text-primary); }
  .seg-btn.active {
    background: var(--bg-surface); color: var(--text-primary);
    font-weight: 600; box-shadow: var(--shadow-sm);
  }

  /* Surfaces & Headers */
  .page-head {
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; flex-wrap: wrap;
    padding-bottom: 12px; border-bottom: 1px solid var(--border-subtle);
  }
  .page-title { font-size: 16px; font-weight: 700; margin: 0; letter-spacing: -0.01em; }
  .page-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; }

  .card {
    border: 1px solid var(--border-subtle); border-radius: var(--radius-lg);
    background: var(--bg-surface); padding: 14px 16px;
  }
  .sync-strip {
    display: flex; align-items: center; justify-content: space-between;
    gap: 10px 14px; flex-wrap: wrap;
    padding: 10px 14px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
  }
  .sync-label { font-size: 12.5px; font-weight: 700; color: var(--text-primary); white-space: nowrap; }
  .sync-check { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--text-secondary); cursor: pointer; white-space: nowrap; }

  .alert-banner {
    border: 1px solid var(--warn-border); background: var(--warn-soft); color: var(--warn);
    border-radius: var(--radius-md); overflow: hidden;
  }
  .alert-banner.is-danger { border-color: var(--danger-border); background: var(--danger-soft); color: var(--danger); }
  .alert-banner summary {
    padding: 8px 12px; cursor: pointer; font-weight: 600; font-size: 12.5px;
    list-style: none; display: flex; align-items: center; justify-content: space-between;
  }
  .alert-banner summary::-webkit-details-marker { display: none; }
  .alert-banner summary::after { content: "查看详情"; font-size: 11.5px; font-weight: 500; opacity: 0.85; }
  .alert-banner[open] summary::after { content: "收起"; }
  .alert-list { margin: 0; padding: 0 16px 10px 30px; font-size: 12px; display: flex; flex-direction: column; gap: 3px; }

  /* Agent Cards Grid */
  .agents-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 330px), 1fr));
    gap: 14px;
  }
  .agent-card {
    position: relative; overflow: hidden;
    border: 1px solid var(--border-subtle); border-radius: var(--radius-lg);
    background: var(--bg-surface); padding: 15px 16px 12px;
    display: flex; flex-direction: column; gap: 11px;
    transition: border-color 140ms ease, box-shadow 140ms ease;
  }
  .agent-card:hover { border-color: var(--border-strong); box-shadow: var(--shadow-sm); }
  .agent-card.has-issue { border-color: var(--danger-border); }
  .agent-accent { position: absolute; top: 0; left: 0; right: 0; height: 3px; background: var(--agent-color, var(--accent)); }
  .agent-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .agent-identity { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .agent-dot { width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0; display: inline-block; background: var(--agent-color, var(--accent)); }
  .agent-name { font-size: 14.5px; font-weight: 700; letter-spacing: -0.01em; white-space: nowrap; }
  .agent-fmt {
    font-family: var(--font-mono); font-size: 10.5px; padding: 1px 6px;
    border-radius: 4px; background: var(--bg-subtle); color: var(--text-muted);
    border: 1px solid var(--border-subtle); text-transform: uppercase;
  }
  .agent-summary {
    display: grid; grid-template-columns: auto 1fr; gap: 3px 10px;
    font-size: 12px; padding: 8px 10px; border-radius: var(--radius-md); background: var(--bg-subtle);
  }
  .agent-summary .k { color: var(--text-muted); white-space: nowrap; }
  .agent-summary .v { color: var(--text-primary); text-align: right; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
  .agent-control { display: flex; flex-direction: column; gap: 4px; }
  .agent-control-label { font-size: 11.5px; font-weight: 600; color: var(--text-secondary); }
  .agent-control-row { display: flex; align-items: center; gap: 6px; }
  .agent-control-row .select { flex: 1 1 0; width: 100%; }
  .agent-foot {
    display: flex; align-items: center; justify-content: space-between; gap: 6px;
    padding-top: 8px; border-top: 1px solid var(--border-subtle); flex-wrap: wrap;
  }
  .agent-err {
    font-size: 11.5px; padding: 6px 8px; border-radius: var(--radius-sm);
    background: var(--danger-soft); color: var(--danger);
    border: 1px solid var(--danger-border); word-break: break-word;
  }

  /* Badges */
  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border-radius: 999px;
    border: 1px solid var(--border-subtle); font-size: 11px; font-weight: 600;
    background: var(--bg-subtle); color: var(--text-secondary); white-space: nowrap;
  }
  .badge-ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge-warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }
  .badge-danger { background: var(--danger-soft); color: var(--danger); border-color: var(--danger-border); }
  .badge-info { background: var(--info-soft); color: var(--info); border-color: var(--info-border); }

  .empty {
    padding: 22px 16px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md);
    color: var(--text-muted); font-size: 12.5px; text-align: center;
    display: flex; flex-direction: column; align-items: center; gap: 10px;
  }

  /* Lists & Tables */
  .table-wrap { overflow-x: auto; max-width: 100%; border: 1px solid var(--border-subtle); border-radius: var(--radius-md); background: var(--bg-surface); }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { padding: 8px 9px; border-bottom: 1px solid var(--border-subtle); text-align: left; vertical-align: middle; white-space: nowrap; }
  th { background: var(--bg-subtle); color: var(--text-secondary); font-weight: 600; font-size: 11.5px; }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
  td.actions, th.actions { text-align: right; width: 1%; white-space: nowrap; }
  td.wrap-cell { white-space: normal; word-break: break-word; overflow-wrap: anywhere; max-width: 260px; }
  tr:last-child td { border-bottom: none; }
  tbody tr:hover { background: var(--bg-subtle); }
  tbody tr.is-active-row { background: var(--ok-soft); }
  .row-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: 4px; }
  .primary-cell { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .primary-title { font-weight: 600; color: var(--text-primary); }
  .primary-sub { font-size: 11.5px; color: var(--text-muted); line-height: 1.4; }

  /* Collapsible details */
  details.panel { border: 1px solid var(--border-subtle); border-radius: var(--radius-lg); background: var(--bg-surface); overflow: hidden; }
  details.panel > summary {
    padding: 10px 14px; cursor: pointer; font-weight: 600; font-size: 12.5px;
    color: var(--text-secondary); background: var(--bg-subtle); list-style: none;
    display: flex; align-items: center; justify-content: space-between;
  }
  details.panel > summary::-webkit-details-marker { display: none; }
  details.panel > summary::after { content: "展开"; font-size: 11.5px; color: var(--text-muted); font-weight: 500; }
  details.panel[open] > summary::after { content: "收起"; }
  details.panel > .panel-body { padding: 14px; }

  /* Usage & Charts */
  .grid-kpi { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
  .kpi-card { display: flex; flex-direction: column; gap: 3px; }
  .kpi-label { font-size: 12px; color: var(--text-muted); display: flex; align-items: center; justify-content: space-between; gap: 6px; }
  .kpi-value { font-size: 22px; font-weight: 700; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; }
  .kpi-sub { font-size: 11.5px; color: var(--text-muted); font-variant-numeric: tabular-nums; }
  .section-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
  .section-title { font-weight: 700; font-size: 14px; margin: 0; }

  .chart-wrap { position: relative; width: 100%; }
  .chart-svg { display: block; width: 100%; height: auto; }
  .chart-svg text { fill: var(--viz-axis); font-family: var(--font-sans); font-size: 11px; }
  .chart-svg .grid { stroke: var(--viz-grid); stroke-width: 1; shape-rendering: crispEdges; }
  .chart-svg .avg-line { stroke: var(--viz-avg); stroke-width: 1.2; stroke-dasharray: 4 4; }
  .chart-svg .avg-lbl { fill: var(--viz-axis); font-size: 10.5px; }
  .chart-svg .lbl { fill: var(--text-secondary); font-weight: 600; }
  .chart-svg .bar { transition: opacity 120ms ease; }
  .chart-svg .bar-total { fill: var(--viz-total); }
  .chart-svg .bar-input { fill: var(--viz-input); }
  .chart-svg .bar-cache-read { fill: var(--viz-cache-read); }
  .chart-svg .bar-cache-write { fill: var(--viz-cache-write); }
  .chart-svg .bar-output { fill: var(--viz-output); }
  .chart-svg .bar.is-hover { opacity: 0.76; }
  .chart-svg .today-dot { fill: var(--accent); }
  .chart-svg .hit { fill: transparent; cursor: pointer; outline: none; }
  .chart-svg .hit:focus-visible { stroke: var(--accent); stroke-width: 1.5; }
  .legend { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 11.5px; color: var(--text-secondary); margin-bottom: 6px; }
  .legend-item { display: inline-flex; align-items: center; gap: 5px; }
  .legend-swatch { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }

  .viz-tooltip {
    position: absolute; z-index: 10; pointer-events: none; min-width: 196px;
    padding: 8px 11px; border-radius: var(--radius-md);
    background: var(--viz-tooltip-bg); color: var(--viz-tooltip-text);
    box-shadow: var(--shadow-md); font-size: 12px; line-height: 1.55;
  }
  .viz-tooltip .t-title { font-weight: 700; margin-bottom: 3px; border-bottom: 1px solid rgba(255,255,255,0.12); padding-bottom: 2px; }
  .viz-tooltip .t-row { display: flex; justify-content: space-between; gap: 14px; font-variant-numeric: tabular-nums; }
  .viz-tooltip .t-row .t-k { opacity: 0.78; }

  .share-cell { display: flex; align-items: center; gap: 6px; justify-content: flex-end; }
  .share-track { width: 48px; height: 6px; border-radius: 999px; background: var(--bg-subtle); overflow: hidden; flex-shrink: 0; }
  .share-fill { height: 100%; background: var(--viz-total); border-radius: 999px; }
  th.sortable-th { cursor: pointer; user-select: none; }
  th.sortable-th:hover { color: var(--text-primary); background: var(--bg-hover); }
  th.sortable-th:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  tr.expand-detail-row td { background: var(--bg-subtle); white-space: normal; padding: 12px 14px; }
  .lineage-models { display: flex; flex-wrap: wrap; gap: 4px; max-width: 260px; }

  /* CC Switch Workbench Tabs & Supplier Cards */
  .agent-tabs { display: flex; flex-wrap: wrap; gap: 8px; }
  .agent-tab {
    display: inline-flex; align-items: center; gap: 7px; padding: 7px 12px;
    border-radius: var(--radius-md); border: 1px solid var(--border-subtle);
    background: var(--bg-surface); color: var(--text-secondary); font: inherit;
    cursor: pointer; transition: border-color 120ms ease, background 120ms ease;
  }
  .agent-tab:hover { background: var(--bg-hover); color: var(--text-primary); }
  .agent-tab.active { border-color: var(--tab-color, var(--accent)); background: var(--bg-surface); color: var(--text-primary); box-shadow: inset 0 -2px 0 var(--tab-color, var(--accent)); }
  .agent-tab-name { font-weight: 600; font-size: 13px; }
  .agent-tab-count { font-size: 11px; padding: 0 6px; border-radius: 999px; background: var(--bg-subtle); color: var(--text-muted); font-variant-numeric: tabular-nums; }
  .agent-tab-model { font-size: 11px; max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .workbench-status-bar { padding: 10px 14px; display: flex; flex-direction: column; gap: 4px; }

  .supplier-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 330px), 1fr)); gap: 14px; }
  .supplier-card {
    position: relative; overflow: hidden; border: 1px solid var(--border-subtle);
    border-radius: var(--radius-lg); background: var(--bg-surface); padding: 15px 16px 12px;
    display: flex; flex-direction: column; gap: 10px;
    transition: border-color 140ms ease, box-shadow 140ms ease;
  }
  .supplier-card:hover { border-color: var(--border-strong); box-shadow: var(--shadow-sm); }
  .supplier-card.is-current { border-color: var(--ok-border); box-shadow: 0 0 0 1px var(--ok-border) inset; }
  .supplier-meta { display: flex; flex-direction: column; gap: 3px; min-height: 32px; }
  .supplier-notes { white-space: normal; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }

  .card-form-panel { border-color: var(--accent); }
  .form-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 235px), 1fr)); gap: 10px 14px; }
  .field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .field-label { font-size: 11.5px; font-weight: 600; color: var(--text-secondary); }
  .field-hint { font-size: 11px; color: var(--text-muted); line-height: 1.35; }
  .chip-row { display: flex; flex-wrap: wrap; gap: 4px; max-width: 200px; }
`;
document.head.appendChild(styleEl);

// View state
let currentData = null;
let currentView = "agents"; // "agents" | "keys" | "models" | "usage"
let currentCommand = "overview";
let currentRange = 14;
let chartMode = "total";
let breakdownDim = "tool";
let keyToolFilter = "all";
let keySearch = "";
let modelToolFilter = "claude";
let modelSearch = "";
let syncSourceTool = "claude";
let syncIncludeUnconfigured = false;
let syncKeepTargetKey = false;
let syncTargetChecked = {};
let keyPageTab = "keys"; // "keys" | "lineage"
let workbenchAgentTab = "";
let workbenchForm = null;
let workbenchSearch = "";
let workbenchSortMode = "default";
let vaultForm = null;
let vaultCardForm = null;
let vaultExpandedFps = {};

function ensureSyncTargetDefaults(agents) {
  for (const a of agents || []) {
    if (!(a.id in syncTargetChecked)) {
      syncTargetChecked[a.id] = (a.id === "codex" || a.id === "kimi");
    }
  }
}

function getSelectedSyncTargets(sourceId) {
  return Object.keys(syncTargetChecked).filter((k) => k !== sourceId && syncTargetChecked[k]);
}

function h(tag, attrs, children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = String(v);
    else if (k === "style") node.style.cssText = String(v);
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, String(v));
  }
  for (const child of (Array.isArray(children) ? children : [children])) {
    if (child === undefined || child === null || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function fmtInt(n) { return Number(n || 0).toLocaleString("en-US"); }
function fmtCompact(n) {
  const v = Number(n || 0);
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return String(Math.round(v));
}
function fmtPct(rate) { return `${(Number(rate || 0) * 100).toFixed(1)}%`; }

function runCommand(command, params) {
  parent.postMessage({ type: "run", command, params: params || {} }, "*");
}

function navigateCommand(command, params) {
  parent.postMessage({ type: "navigate", command, params: params || {} }, "*");
}

let lastReportedHeight = 0;
function reportHeight() {
  requestAnimationFrame(() => {
    const height = Math.ceil(root.getBoundingClientRect().height + 24);
    if (Math.abs(height - lastReportedHeight) < 2) return;
    lastReportedHeight = height;
    parent.postMessage({ type: "resize", height }, "*");
  });
}
if (typeof ResizeObserver !== "undefined") {
  new ResizeObserver(() => reportHeight()).observe(root);
}

function getAgentSpecs(data) {
  if (Array.isArray(data?.agents) && data.agents.length > 0) return data.agents;
  return (data?.tools || []).map((t) => ({
    id: t.tool, display_name: t.tool, short_name: t.tool,
    config_format: "conf", color: "#6366f1", supports_usage: true,
  }));
}

function getAgentSpec(agents, toolId) {
  return agents.find((a) => a.id === toolId) || { id: toolId, display_name: toolId, short_name: toolId, config_format: "conf", color: "#6366f1" };
}

function buildGroupedPresetOptions(presets) {
  const byProv = new Map();
  for (const ps of presets || []) {
    const key = ps.provider_name || ps.provider || "其他";
    if (!byProv.has(key)) byProv.set(key, []);
    byProv.get(key).push(ps);
  }
  const nodes = [];
  for (const [provLabel, list] of byProv.entries()) {
    nodes.push(h("optgroup", { label: provLabel }, list.map((ps) =>
      h("option", { value: ps.name, text: `${ps.name}${ps.model && ps.model !== ps.name ? ` · ${ps.model}` : ""}` })
    )));
  }
  return nodes;
}

const _tableSortMemory = new Map();

function _readTableSort(storageKey, fallback) {
  if (storageKey) {
    try {
      const raw = window.sessionStorage.getItem(`aicli:sort:${storageKey}`);
      if (raw) {
        const p = JSON.parse(raw);
        if (p && typeof p.key === "string" && (p.dir === "asc" || p.dir === "desc")) return { key: p.key, dir: p.dir };
      }
    } catch (_) { /* sandbox iframe without storage */ }
    if (_tableSortMemory.has(storageKey)) return { ..._tableSortMemory.get(storageKey) };
  }
  return fallback ? { ...fallback } : null;
}

function _saveTableSort(storageKey, state) {
  if (!storageKey || !state) return;
  _tableSortMemory.set(storageKey, { ...state });
  try { window.sessionStorage.setItem(`aicli:sort:${storageKey}`, JSON.stringify(state)); } catch (_) {}
}

function _compareSortValues(a, b, dir = "asc") {
  const ea = a === undefined || a === null || a === "";
  const eb = b === undefined || b === null || b === "";
  if (ea && eb) return 0;
  if (ea) return 1; // empty values stay at bottom regardless of sort direction
  if (eb) return -1;
  let cmp;
  if (typeof a === "number" && typeof b === "number") cmp = a === b ? 0 : (a < b ? -1 : 1);
  else if (typeof a === "boolean" && typeof b === "boolean") cmp = a === b ? 0 : (a ? 1 : -1);
  else cmp = String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
  return dir === "desc" ? -cmp : cmp;
}

function _normalizeSortChain(ds, extra) {
  const arr = [];
  if (Array.isArray(ds)) arr.push(...ds);
  else if (ds) arr.push(ds);
  if (Array.isArray(extra)) arr.push(...extra);
  const norm = [];
  for (const s of arr) {
    if (!s) continue;
    const item = typeof s === "string" ? { key: s, dir: "asc" } : { key: s.key, dir: s.dir === "desc" ? "desc" : "asc" };
    if (item.key && !norm.some((x) => x.key === item.key)) norm.push(item);
  }
  return norm;
}

function buildTable(columns, rows, options = {}) {
  const chain = _normalizeSortChain(options.defaultSort, options.secondarySort);
  const storageKey = options.storageKey || "dashboard-table";
  let state = _readTableSort(storageKey, chain[0] || null);
  const secondary = chain.slice(1);
  const thead = h("thead");
  const theadRow = h("tr");
  thead.appendChild(theadRow);
  const tbody = h("tbody");
  const isSortable = (c) => c.sortable !== false && c.key !== "actions" && Boolean(c.key || c.sortKey);
  const sortKeyOf = (c) => c.sortKey || c.key;
  const colBySortKey = (k) => columns.find((c) => sortKeyOf(c) === k);
  const valueOf = (col, r) => (col.sortValue ? col.sortValue(r) : r[col.sortKey || col.key]);

  function sortedRows() {
    const decorated = rows.map((r, idx) => ({ r, idx }));
    decorated.sort((a, b) => {
      if (state && state.key) {
        const col = colBySortKey(state.key);
        if (col && isSortable(col)) {
          const cmp = _compareSortValues(valueOf(col, a.r), valueOf(col, b.r), state.dir);
          if (cmp !== 0) return cmp;
        }
      }
      for (const sec of secondary) {
        const col = colBySortKey(sec.key);
        if (!col || !isSortable(col)) continue;
        const cmp = _compareSortValues(valueOf(col, a.r), valueOf(col, b.r), sec.dir);
        if (cmp !== 0) return cmp;
      }
      return a.idx - b.idx;
    });
    return decorated.map((x) => x.r);
  }

  const ctx = {
    refresh: () => { renderHead(); renderBody(); reportHeight(); },
  };

  function renderHead() {
    while (theadRow.firstChild) theadRow.removeChild(theadRow.firstChild);
    columns.forEach((c) => {
      const sortable = isSortable(c);
      const sk = sortKeyOf(c);
      const active = sortable && state && state.key === sk;
      const baseCls = c.cls || (c.num ? "num" : "");
      const thCls = [baseCls, sortable ? "sortable-th" : ""].filter(Boolean).join(" ");
      const th = h("th", {
        class: thCls,
        "aria-sort": sortable ? (active ? (state.dir === "asc" ? "ascending" : "descending") : "none") : undefined,
        scope: "col",
        tabindex: sortable ? "0" : undefined,
      }, [
        h("span", { text: c.label }),
        sortable
          ? h("span", { class: active ? "" : "muted", style: active ? "margin-left:4px;font-size:10px" : "margin-left:4px;font-size:10px;opacity:0.45", text: active ? (state.dir === "asc" ? "▲" : "▼") : "↕" })
          : null,
      ]);
      if (sortable) {
        const toggleSort = () => {
          if (state && state.key === sk) {
            state.dir = state.dir === "asc" ? "desc" : "asc";
          } else {
            state = { key: sk, dir: c.defaultSortDir || "asc" };
          }
          _saveTableSort(storageKey, state);
          renderHead();
          renderBody();
          reportHeight();
        };
        th.addEventListener("click", toggleSort);
        th.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            toggleSort();
          }
        });
      }
      theadRow.appendChild(th);
    });
  }

  function renderBody() {
    while (tbody.firstChild) tbody.removeChild(tbody.firstChild);
    for (const r of sortedRows()) {
      tbody.appendChild(h("tr", { class: r._rowClass || "" }, columns.map((c) => {
        const tdCls = c.cls || (c.num ? "num" : (c.mono ? "mono" : ""));
        if (c.render) return h("td", { class: tdCls }, c.render(r, ctx));
        const val = r[c.key];
        return h("td", { class: tdCls, text: val === undefined || val === null ? "-" : String(val) });
      })));
      if (r._expanded && typeof options.renderExpanded === "function") {
        tbody.appendChild(h("tr", { class: "expand-detail-row" }, h("td", { colspan: columns.length }, options.renderExpanded(r, ctx))));
      }
    }
  }

  renderHead();
  renderBody();
  return h("div", { class: "table-wrap" }, h("table", {}, [thead, tbody]));
}

// =========================================================================
// Page 1: Agent 工作台 ("agents") — CC Switch 式单 Agent 供应商卡片墙
// =========================================================================
const PROVIDER_COLORS = {
  deepseek: "#4d6bfe",
  volc: "#f97316",
  antdigital: "#1677ff",
  zhipu: "#3b82f6",
  mimo: "#ff6900",
  anthropic: "#d97757",
  google_gemini: "#4285f4",
  openai: "#10a37f",
};

function providerColor(providerId, fallback) {
  return PROVIDER_COLORS[providerId] || fallback || "#6366f1";
}

function compactParams(obj) {
  const out = {};
  for (const [k, v] of Object.entries(obj || {})) {
    if (v === undefined || v === null || v === "") continue;
    out[k] = v;
  }
  return out;
}

function defaultPresetForTool(data, tool, providerId) {
  const list = (data.catalog && data.catalog.presets && data.catalog.presets[tool]) || [];
  const matched = list.filter((ps) => !providerId || ps.provider === providerId);
  const builtin = matched.find((ps) => ps.is_builtin);
  const chosen = builtin || matched[0];
  return chosen ? chosen.name : "";
}

function providersForTool(data, tool) {
  const all = (data.catalog && data.catalog.providers) || [];
  return all.filter((p) => !p.supported_tools || !p.supported_tools.length || p.supported_tools.includes(tool));
}

function newCardFormState(data, mode, opts) {
  const o = opts || {};
  const tool = o.tool || "claude";
  const p = o.card || null;
  if (mode === "edit" && p) {
    return {
      mode: "edit",
      cardId: p.id,
      tool: p.tool,
      origTool: p.tool,
      provider: p.provider,
      providerName: p.provider_name,
      preset: p.preset,
      origPreset: p.preset,
      keyFingerprint: p.key_fingerprint,
      origKeyFingerprint: p.key_fingerprint,
      origCustomName: p.custom_name || "",
      customName: p.custom_name || "",
      clearCustomName: false,
      accountLabel: p.account_label || "",
      priority: String(p.priority == null ? 100 : p.priority),
      origPriority: String(p.priority == null ? 100 : p.priority),
      notes: p.notes || "",
      origNotes: p.notes || "",
      apiKey: "",
      error: "",
    };
  }
  if (mode === "duplicate" && p) {
    const targetTool = o.targetTool || p.tool;
    return {
      mode: "duplicate",
      cardId: p.id,
      origTool: p.tool,
      targetTool,
      provider: p.provider,
      preset: p.preset,
      newLabel: `${p.alias} 副本`,
      keyFingerprint: "",
      apiKey: "",
      error: "",
    };
  }
  const accounts = (data.keys && data.keys.key_accounts) || [];
  const firstAcc = accounts[0] || null;
  const provider = (firstAcc && firstAcc.provider) || (providersForTool(data, tool)[0] || {}).id || "";
  const sourceMode = firstAcc ? "vault" : "new";
  return {
    mode: "add",
    tool,
    sourceMode,
    provider,
    preset: defaultPresetForTool(data, tool, provider),
    keyFingerprint: firstAcc ? firstAcc.key_fingerprint : "",
    apiKey: "",
    customName: "",
    label: "",
    notes: "",
    error: "",
  };
}

function openWorkbenchForm(mode, opts) {
  workbenchForm = newCardFormState(currentData, mode, opts);
  draw();
}

function renderCardFormPanel(data, agents, formState, redraw, onClose) {
  const isAdd = formState.mode === "add";
  const isEdit = formState.mode === "edit";
  const isDup = formState.mode === "duplicate";
  const effTool = isDup ? formState.targetTool : formState.tool;
  const agentSpec = getAgentSpec(agents, effTool);
  const title = isAdd
    ? `添加供应商卡 → ${agentSpec.display_name}`
    : isEdit
      ? `编辑供应商卡：${formState.customName || formState.accountLabel || formState.preset}（${agentSpec.display_name}）`
      : `复制供应商卡（${agentSpec.display_name}）`;

  const errorBox = h("div", {
    class: "agent-err",
    style: `display:${formState.error ? "block" : "none"};margin-top:8px`,
    text: formState.error || "",
  });
  function showError(msg) {
    formState.error = msg || "";
    errorBox.textContent = formState.error;
    errorBox.style.display = formState.error ? "block" : "none";
  }

  const fields = h("div", { class: "form-grid" });
  function field(labelText, control, hintText) {
    const kids = [h("label", { class: "field-label", text: labelText }), control];
    if (hintText) kids.push(h("div", { class: "field-hint", text: hintText }));
    return h("div", { class: "field" }, kids);
  }

  if (isAdd) {
    const vaultRadio = h("input", {
      type: "radio", name: "card-key-source", checked: formState.sourceMode === "vault",
      onchange: () => { formState.sourceMode = "vault"; redraw(); },
    });
    const newRadio = h("input", {
      type: "radio", name: "card-key-source", checked: formState.sourceMode === "new",
      onchange: () => { formState.sourceMode = "new"; redraw(); },
    });
    fields.appendChild(field("密钥来源", h("div", { class: "row", style: "height:30px;gap:14px" }, [
      h("label", { class: "sync-check" }, [vaultRadio, h("span", { text: "从密钥库选已有 Key" })]),
      h("label", { class: "sync-check" }, [newRadio, h("span", { text: "录入新 API Key" })]),
    ])));

    if (formState.sourceMode === "vault") {
      const accounts = (data.keys && data.keys.key_accounts) || [];
      const sel = h("select", {
        class: "select", value: formState.keyFingerprint,
        onchange: (e) => {
          formState.keyFingerprint = e.target.value;
          const acc = accounts.find((a) => a.key_fingerprint === formState.keyFingerprint);
          if (acc && acc.provider) {
            formState.provider = acc.provider;
            formState.preset = defaultPresetForTool(data, effTool, acc.provider);
          }
          redraw();
        },
      }, accounts.map((a) => h("option", {
        value: a.key_fingerprint,
        selected: a.key_fingerprint === formState.keyFingerprint,
        text: `${a.label} · ${a.secret_masked}（${a.provider_name || a.provider}）`,
      })));
      if (!accounts.length) sel.appendChild(h("option", { value: "", text: "密钥库暂无主档，请改用录入新 Key" }));
      fields.appendChild(field("密钥库 Key 主档", sel, "选 Key 会自动带出对应提供方，可在下方改预设"));
    } else {
      fields.appendChild(field("主档别名（结算账号名）", h("input", {
        class: "input", type: "text", value: formState.label, placeholder: "如 DeepSeek 官方结算B",
        oninput: (e) => { formState.label = e.target.value; },
      }), "用于以后在密钥库中一眼区分不同结算账号"));
      fields.appendChild(field("API Key", h("input", {
        class: "input", type: "password", value: formState.apiKey, placeholder: "粘贴 API Key（输入隐藏）",
        autocomplete: "off", oninput: (e) => { formState.apiKey = e.target.value; },
      }), "自动加密存入 Windows DPAPI"));
    }
  }

  if (isDup) {
    const toolSel = h("select", {
      class: "select",
      onchange: (e) => {
        formState.targetTool = e.target.value;
        const psList = (data.catalog.presets[formState.targetTool] || []).filter((ps) => ps.provider === formState.provider);
        formState.preset = psList.length ? (defaultPresetForTool(data, formState.targetTool, formState.provider) || psList[0].name) : "";
        redraw();
      },
    }, agents.map((a) => h("option", { value: a.id, selected: a.id === formState.targetTool, text: a.display_name })));
    fields.appendChild(field("复制到哪个 Agent", toolSel));
    fields.appendChild(field("新卡显示名", h("input", {
      class: "input", type: "text", value: formState.newLabel,
      oninput: (e) => { formState.newLabel = e.target.value; },
    }), "默认在原卡名后加「副本」，可改成结算名方便识别"));
    fields.appendChild(field("新卡改绑另一把 Key（可选）", (() => {
      const accounts = (data.keys && data.keys.key_accounts) || [];
      return h("select", {
        class: "select",
        onchange: (e) => { formState.keyFingerprint = e.target.value; },
      }, [
        h("option", { value: "", text: "不指定：沿用原卡的物理 Key" }),
        ...accounts.map((a) => h("option", {
          value: a.key_fingerprint, selected: a.key_fingerprint === formState.keyFingerprint,
          text: `${a.label} · ${a.secret_masked}（${a.provider_name}）`,
        })),
      ]);
    })()));
    fields.appendChild(field("或录入一把新 API Key（可选）", h("input", {
      class: "input", type: "password", value: formState.apiKey, placeholder: "留空则不另录新 Key",
      autocomplete: "off", oninput: (e) => { formState.apiKey = e.target.value; },
    }), "填入后会以该 Key 建主档或复用同指纹主档"));
  }

  // Provider & Preset selection (add / duplicate editable; edit locked to card provider so preset never mismatches)
  if (isEdit) {
    fields.appendChild(field("提供方", h("input", { class: "input", value: formState.providerName || formState.provider, disabled: true })));
  } else {
    const provList = providersForTool(data, effTool);
    const provSel = h("select", {
      class: "select",
      onchange: (e) => {
        formState.provider = e.target.value;
        formState.preset = defaultPresetForTool(data, effTool, formState.provider);
        redraw();
      },
    }, provList.map((p) => h("option", { value: p.id, selected: p.id === formState.provider, text: `${p.display_name}（${p.id}）` })));
    if (!provList.some((p) => p.id === formState.provider) && formState.provider) {
      provSel.appendChild(h("option", { value: formState.provider, selected: true, text: formState.provider }));
    }
    fields.appendChild(field("提供方", provSel));
  }

  const presetOptions = ((data.catalog.presets && data.catalog.presets[effTool]) || []).filter((ps) => ps.provider === formState.provider);
  const presetSel = h("select", {
    class: "select",
    onchange: (e) => { formState.preset = e.target.value; },
  }, presetOptions.map((ps) => h("option", {
    value: ps.name, selected: ps.name === formState.preset,
    text: `${ps.name} · ${ps.model}${ps.is_1m ? " (1M)" : ""}`,
  })));
  if (formState.preset && !presetOptions.some((ps) => ps.name === formState.preset)) {
    presetSel.appendChild(h("option", { value: formState.preset, selected: true, text: formState.preset }));
  }
  fields.appendChild(field("模型预设", presetSel, presetOptions.length === 0 ? `该提供方在 ${effTool} 下暂无预设，请到「模型管理」添加` : ""));

  if (isEdit) {
    const cnInput = h("input", {
      class: "input", type: "text", value: formState.customName,
      placeholder: `留空跟随主档名：${formState.accountLabel || ""}`,
      disabled: formState.clearCustomName,
      oninput: (e) => { formState.customName = e.target.value; },
    });
    fields.appendChild(field("卡片显示名（本卡专属）", cnInput, "只在当前这张卡上覆盖名称；密钥库主档名不受影响"));
    const clearChk = h("input", {
      type: "checkbox", checked: formState.clearCustomName,
      onchange: (e) => { formState.clearCustomName = Boolean(e.target.checked); redraw(); },
    });
    fields.appendChild(field("恢复跟随主档", h("label", { class: "sync-check", style: "height:30px" }, [
      clearChk, h("span", { text: `清除覆盖名，显示主档名「${formState.accountLabel || "-"}」` }),
    ])));

    const accounts = (data.keys && data.keys.key_accounts) || [];
    const linkSel = h("select", {
      class: "select",
      onchange: (e) => { formState.keyFingerprint = e.target.value; },
    }, accounts.map((a) => h("option", {
      value: a.key_fingerprint, selected: a.key_fingerprint === formState.keyFingerprint,
      text: `${a.label} · ${a.secret_masked}`,
    })));
    fields.appendChild(field("绑定密钥库 Key", linkSel, "改绑另一把 Key 后本卡密钥自动切换为该主档"));

    fields.appendChild(field("优先级（越小越优先）", h("input", {
      class: "input", type: "number", value: formState.priority,
      oninput: (e) => { formState.priority = e.target.value; },
    })));
    fields.appendChild(field("单独更换本卡 Key（可选）", h("input", {
      class: "input", type: "password", value: formState.apiKey, placeholder: "留空不改；共享槽会自动隔离新槽",
      autocomplete: "off", oninput: (e) => { formState.apiKey = e.target.value; },
    })));
  }

  if (isAdd) {
    fields.appendChild(field("卡片显示名（可选）", h("input", {
      class: "input", type: "text", value: formState.customName, placeholder: "留空则跟随密钥主档别名",
      oninput: (e) => { formState.customName = e.target.value; },
    }), "同一主档在不同 Agent 或同 Agent 多张卡可各有显示名"));
  }

  if (!isDup) {
    fields.appendChild(field("备注", h("input", {
      class: "input", type: "text", value: formState.notes || "", placeholder: "如：国内结算主号 / 备用额度",
      oninput: (e) => { formState.notes = e.target.value; },
    })));
  }

  function onSubmit() {
    if (isAdd) {
      if (!formState.provider) { showError("请选择提供方"); return; }
      if (!formState.preset) { showError("当前提供方在该 Agent 下没有可用预设，请先到「模型管理」添加"); return; }
      const params = { tool: formState.tool, provider: formState.provider, preset: formState.preset };
      if (formState.sourceMode === "vault") {
        if (!formState.keyFingerprint) { showError("请从密钥库选择一把 Key 主档"); return; }
        params.key_fingerprint = formState.keyFingerprint;
      } else {
        const k = (formState.apiKey || "").trim();
        if (!k) { showError("请粘贴新 API Key，或切换为从密钥库选择已有 Key"); return; }
        params.api_key = k;
        if (formState.label.trim()) params.label = formState.label.trim();
      }
      if (formState.customName.trim()) params.custom_name = formState.customName.trim();
      if (formState.notes.trim()) params.notes = formState.notes.trim();
      onClose();
      runCommand("keys-card-add", params);
      return;
    }
    if (isEdit) {
      const params = { id: formState.cardId };
      if (formState.clearCustomName || (!formState.customName.trim() && formState.origCustomName)) {
        params.clear_custom_name = true;
      } else if (formState.customName.trim() && formState.customName.trim() !== formState.origCustomName) {
        params.custom_name = formState.customName.trim();
      }
      if (formState.preset && formState.preset !== formState.origPreset) params.preset = formState.preset;
      if (formState.keyFingerprint && formState.keyFingerprint !== formState.origKeyFingerprint) params.link_fingerprint = formState.keyFingerprint;
      const prStr = String(formState.priority || "").trim();
      if (prStr !== "" && prStr !== formState.origPriority && Number.isFinite(Number(prStr))) params.priority = Number(prStr);
      if (formState.notes !== formState.origNotes) params.notes = formState.notes;
      const k = (formState.apiKey || "").trim();
      if (k) params.api_key = k;
      if (Object.keys(params).length === 1) { showError("没有任何待保存的修改"); return; }
      onClose();
      runCommand("keys-update", params);
      return;
    }
    // duplicate
    if (!(formState.newLabel || "").trim()) { showError("请填写新卡显示名"); return; }
    const params = { id: formState.cardId, new_label: formState.newLabel.trim() };
    if (formState.targetTool && formState.targetTool !== formState.origTool) params.target_tool = formState.targetTool;
    if (formState.preset) params.preset = formState.preset;
    if (formState.keyFingerprint) params.key_fingerprint = formState.keyFingerprint;
    if ((formState.apiKey || "").trim()) params.api_key = formState.apiKey.trim();
    onClose();
    runCommand("keys-card-duplicate", params);
  }

  const panel = h("div", { class: "card card-form-panel" }, [
    h("div", { class: "row-between", style: "margin-bottom:10px" }, [
      h("h3", { class: "section-title", text: title }),
      h("button", { class: "btn xs ghost", text: "取消 ✕", onclick: () => onClose() }),
    ]),
    fields,
    errorBox,
    h("div", { class: "row", style: "margin-top:12px;gap:8px" }, [
      h("button", { class: "btn sm primary", text: isAdd ? "创建供应商卡" : (isEdit ? "保存修改" : "确认复制"), onclick: onSubmit }),
      h("button", { class: "btn sm", text: "取消", onclick: () => onClose() }),
    ]),
  ]);
  return panel;
}

function renderSupplierCard(p, spec, data, onEdit, onDuplicate) {
  const cColor = providerColor(p.provider, spec.color);
  const statusBadge = !p.has_secret
    ? h("span", { class: "badge badge-warn", text: "未配置密钥" })
    : (p.is_active
      ? h("span", { class: "badge badge-ok", text: "使用中" })
      : (p.enabled ? h("span", { class: "badge badge-info", text: "已就绪" }) : h("span", { class: "badge", text: "已停用" })));

  const card = h("div", {
    class: `supplier-card${p.is_active ? " is-current" : ""}`,
    style: `--card-color:${cColor}`,
  }, [
    h("div", { class: "agent-accent", style: `background:${cColor}` }),
    h("div", { class: "agent-head" }, [
      h("div", { class: "agent-identity" }, [
        h("span", { class: "agent-dot", style: `background:${cColor}` }),
        h("span", { class: "agent-name", text: p.alias, title: p.alias }),
      ]),
      statusBadge,
    ]),
    h("div", { class: "agent-summary" }, [
      h("span", { class: "k", text: "提供方" }),
      h("span", { class: "v", text: p.provider_name || p.provider }),
      h("span", { class: "k", text: "模型" }),
      h("span", { class: "v mono", title: p.model || "-", text: p.model || "-" }),
      h("span", { class: "k", text: "密钥" }),
      h("span", { class: "v mono", text: p.secret_masked || "未设置" }),
    ]),
    h("div", { class: "supplier-meta" }, [
      h("div", { class: "row", style: "gap:4px;justify-content:space-between" }, [
        h("span", { class: "small muted mono", text: `预设 ${p.preset}` }),
        p.custom_name && p.account_label ? h("span", { class: "small muted", title: `密钥库主档：${p.account_label}`, text: `主档：${p.account_label}` }) : null,
      ]),
      p.notes ? h("div", { class: "small muted supplier-notes", title: p.notes, text: p.notes }) : null,
    ]),
    h("div", { class: "agent-foot" }, [
      h("div", { class: "row", style: "gap:4px" }, [
        p.has_secret
          ? h("button", {
              class: `btn xs${p.is_active ? "" : " primary"}`, text: p.is_active ? "当前使用" : "切换",
              disabled: p.is_active,
              title: p.is_active ? "该卡已是当前生效配置" : `将 ${spec.display_name} 切换到「${p.alias}」（${p.preset}）`,
              onclick: () => runCommand("keys-use", { profile_id: p.id }),
            })
          : h("span", { class: "small muted", text: "缺密钥" }),
        h("button", { class: "btn xs", text: "编辑", onclick: () => onEdit(p) }),
        h("button", { class: "btn xs", text: "复制", title: "复制一张同名供应商卡，可再改别名或换 Key", onclick: () => onDuplicate(p) }),
      ]),
      h("button", {
        class: "btn xs danger-ghost", text: "移除",
        disabled: p.is_active,
        title: p.is_active ? "正在使用的供应商卡不可移除，请先切换到其他卡" : "仅从工作台移除这张卡；密钥库主档与共享密文槽保留",
        onclick: () => runCommand("keys-delete", { id: p.id }),
      }),
    ]),
  ]);
  return card;
}

function renderAgentsPage(data, agents) {
  const wrap = h("div", { class: "page" });
  const tools = data.tools || [];
  const profiles = data.keys?.profiles || [];
  const accounts = data.keys?.key_accounts || [];
  const presetsMap = data.catalog?.presets || {};

  const validIds = agents.map((a) => a.id);
  if (!workbenchAgentTab || !validIds.includes(workbenchAgentTab)) {
    const saved = data.workbench_tab && validIds.includes(data.workbench_tab) ? data.workbench_tab : (validIds.includes("claude") ? "claude" : (validIds[0] || "claude"));
    workbenchAgentTab = saved;
  }
  const activeTool = workbenchAgentTab;
  const activeSpec = getAgentSpec(agents, activeTool);
  const toolStatus = tools.find((t) => t.tool === activeTool) || { tool: activeTool, exists: false, parseable: true };
  const toolPresets = presetsMap[activeTool] || [];
  const toolCards = profiles.filter((p) => p.tool === activeTool);

  wrap.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "Agent 工作台" }),
      h("div", { class: "page-sub", text: `${accounts.length} 把密钥主档 · ${profiles.length} 张供应商卡 · 同一 Agent 可挂同厂商多把 Key（不同结算账号），切哪张卡用哪个` }),
    ]),
    h("div", { class: "row" }, [
      h("button", { class: "btn sm primary", text: "+ 添加供应商", onclick: () => openWorkbenchForm("add", { tool: activeTool }) }),
      h("button", { class: "btn sm", text: "密钥库", title: "管理主档别名、分发 Key、查看各 Agent 卡片", onclick: () => navigateCommand("keys-view", {}) }),
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => runCommand(currentCommand, {}) }),
    ]),
  ]));

  // Agent tabs (CC Switch style)
  wrap.appendChild(h("div", { class: "agent-tabs" }, agents.map((a) => {
    const cnt = profiles.filter((p) => p.tool === a.id).length;
    const ts = tools.find((t) => t.tool === a.id) || {};
    const active = a.id === activeTool;
    return h("button", {
      class: `agent-tab${active ? " active" : ""}`,
      style: `--tab-color:${a.color || "#6366f1"}`,
      onclick: () => { workbenchAgentTab = a.id; workbenchForm = null; draw(); },
    }, [
      h("span", { class: "agent-dot", style: `background:${a.color || "#6366f1"}` }),
      h("span", { class: "agent-tab-name", text: a.display_name || a.short_name || a.id }),
      h("span", { class: "agent-tab-count", text: String(cnt) }),
      ts.exists ? h("span", { class: "small muted mono agent-tab-model", text: ts.primary_model || "" }) : null,
    ]);
  })));

  // Selected Agent live status + quick model switch + reset/rollback
  const guardErrs = toolStatus.guardrail_errors || [];
  const activeProfile = profiles.find((p) => p.tool === activeTool && p.is_active) || null;
  const modelSel = h("select", { class: "select sm", style: "max-width:230px", "aria-label": "模型预设快切" });
  if (!toolStatus.matched_preset) modelSel.appendChild(h("option", { value: "", text: "选择预设快切…" }));
  for (const grp of buildGroupedPresetOptions(toolPresets)) modelSel.appendChild(grp);
  if (toolStatus.matched_preset) modelSel.value = toolStatus.matched_preset;

  const backups = (data.backups && data.backups[activeTool]) || [];
  const bar = h("div", { class: "card workbench-status-bar" }, [
    h("div", { class: "row-between", style: "gap:8px" }, [
      h("div", { class: "row", style: "gap:8px" }, [
        h("span", { class: "agent-dot", style: `background:${activeSpec.color || "#6366f1"};width:10px;height:10px` }),
        h("strong", { text: activeSpec.display_name }),
        toolStatus.exists
          ? (toolStatus.parseable
              ? (guardErrs.length ? h("span", { class: "badge badge-danger", text: "护栏告警" }) : h("span", { class: "badge badge-ok", text: "已配置" }))
              : h("span", { class: "badge badge-danger", text: "解析失败" }))
          : h("span", { class: "badge", text: "未配置" }),
        h("span", { class: "small muted", text: `当前：${toolStatus.provider || "-"} / ${toolStatus.primary_model || "-"}` }),
        activeProfile ? h("span", { class: "badge badge-info", text: `卡片：${activeProfile.alias}` }) : null,
      ]),
      h("div", { class: "row", style: "gap:6px" }, [
        h("button", { class: "btn xs", text: "重置官方默认账号", onclick: () => runCommand("reset-official", { tool: activeTool }) }),
        backups.length > 0
          ? h("button", { class: "btn xs ghost", text: `备份回滚 (${backups.length})`, onclick: () => navigateCommand("restore", { tool: activeTool }) })
          : null,
      ]),
    ]),
    h("div", { class: "row", style: "margin-top:8px;gap:8px" }, [
      h("span", { class: "small muted", text: "模型预设快切：" }),
      modelSel,
      h("button", {
        class: "btn xs", text: "快切", disabled: !toolPresets.length,
        title: "直接按预设切换（不一定关联具体 Key 档案；推荐优先点下方供应商卡「切换」）",
        onclick: () => { if (modelSel.value) runCommand("use", { tool: activeTool, preset: modelSel.value }); },
      }),
    ]),
  ]);
  wrap.appendChild(bar);
  if (toolStatus.error) wrap.appendChild(h("div", { class: "agent-err", text: toolStatus.error }));
  for (const ge of guardErrs) wrap.appendChild(h("div", { class: "agent-err", text: ge }));

  // Mirror sync strip
  ensureSyncTargetDefaults(agents);
  const validSourceIds = agents.map((a) => a.id);
  if (!validSourceIds.includes(syncSourceTool)) syncSourceTool = validSourceIds[0] || "claude";
  const srcSelect = h("select", {
    class: "select sm", "aria-label": "选择基准 Agent",
    onchange: (e) => { syncSourceTool = e.target.value; draw(); },
  }, agents.map((a) => h("option", { value: a.id, text: a.display_name, selected: a.id === syncSourceTool })));
  const incChk = h("input", {
    type: "checkbox", checked: syncIncludeUnconfigured,
    onchange: (e) => { syncIncludeUnconfigured = Boolean(e.target.checked); },
  });
  const keepKeyChk = h("input", {
    type: "checkbox", checked: syncKeepTargetKey,
    onchange: (e) => { syncKeepTargetKey = Boolean(e.target.checked); },
  });
  wrap.appendChild(h("div", { class: "sync-strip" }, [
    h("div", { class: "row", style: "gap:8px;row-gap:6px" }, [
      h("span", { class: "sync-label", text: "基准同步" }),
      h("span", { class: "small muted", text: "以" }),
      srcSelect,
      h("span", { class: "small muted", text: "为准 →" }),
      ...agents.filter((a) => a.id !== syncSourceTool).map((a) => {
        const chk = h("input", {
          type: "checkbox",
          checked: Boolean(syncTargetChecked[a.id]),
          onchange: (e) => { syncTargetChecked[a.id] = Boolean(e.target.checked); },
        });
        return h("label", { class: "sync-check", title: `目标端：${a.display_name}` }, [
          chk, h("span", { text: a.short_name || a.display_name }),
        ]);
      }),
      h("button", {
        class: "btn sm primary", text: "同步",
        title: "跨协议模型自动映射到各端内置预设（如 Claude deepseek-flash 映射到 Codex/Kimi 的 ds-v4-flash），先预览差异确认后写入",
        onclick: () => {
          const params = { source: syncSourceTool };
          const chosen = getSelectedSyncTargets(syncSourceTool);
          if (chosen.length) params.targets = chosen;
          if (syncIncludeUnconfigured) params.include_unconfigured = true;
          if (syncKeepTargetKey) params.keep_target_key = true;
          runCommand("sync-from", params);
        },
      }),
    ]),
    h("div", { class: "row", style: "gap:12px" }, [
      h("label", { class: "sync-check" }, [keepKeyChk, h("span", { text: "保留目标端原 Key" })]),
      h("label", { class: "sync-check" }, [incChk, h("span", { text: "含未配置工具" })]),
      h("span", { class: "small muted", text: "先预览 diff 再写入并自动备份" }),
    ]),
  ]));

  // Alerts
  const creds = data.creds || {};
  const credAlerts = creds.alerts || [];
  const guardAlerts = tools.flatMap((t) => (t.guardrail_errors || []).map((g) => `[${getAgentSpec(agents, t.tool).display_name}] ${g}`));
  const allAlerts = [...credAlerts, ...guardAlerts];
  if (allAlerts.length > 0) {
    const hasHard = (creds.expired || []).length > 0 || (creds.invalid || []).length > 0 || Boolean(creds.error) || guardAlerts.length > 0;
    wrap.appendChild(h("details", { class: `alert-banner${hasHard ? " is-danger" : ""}`, ontoggle: () => reportHeight() }, [
      h("summary", { text: `需关注告警（${allAlerts.length} 项）` }),
      h("ul", { class: "alert-list" }, allAlerts.map((msg) => h("li", { text: msg }))),
    ]));
  }

  // Inline form (add/edit/duplicate) for current tab
  const formTool = workbenchForm
    ? (workbenchForm.mode === "duplicate" ? workbenchForm.origTool : workbenchForm.tool)
    : "";
  if (workbenchForm && formTool === activeTool) {
    wrap.appendChild(renderCardFormPanel(
      data, agents, workbenchForm,
      () => draw(),
      () => { workbenchForm = null; draw(); }
    ));
  }

  // Toolbar: search + sort + count
  function getFilteredSortedCards() {
    const q = workbenchSearch.trim().toLowerCase();
    const filtered = toolCards.filter((p) => {
      if (!q) return true;
      return `${p.alias} ${p.account_label || ""} ${p.model || ""} ${p.preset} ${p.provider_name || ""} ${p.notes || ""} ${p.secret_masked}`.toLowerCase().includes(q);
    });
    filtered.sort((a, b) => {
      if (workbenchSortMode === "name") return String(a.alias).localeCompare(String(b.alias), undefined, { numeric: true }) || Number(b.is_active) - Number(a.is_active);
      if (workbenchSortMode === "provider") return String(a.provider_name).localeCompare(String(b.provider_name)) || String(a.alias).localeCompare(String(b.alias));
      return (b.is_active ? 1 : 0) - (a.is_active ? 1 : 0) || Number(a.priority || 0) - Number(b.priority || 0) || String(a.id).localeCompare(String(b.id));
    });
    return filtered;
  }
  const sortedCards = getFilteredSortedCards();

  const gridCountTitle = h("h3", { class: "section-title", text: `${activeSpec.display_name} 供应商卡（${sortedCards.length}）` });
  const gridHost = h("div");
  function drawGridOnly() {
    while (gridHost.firstChild) gridHost.removeChild(gridHost.firstChild);
    gridCountTitle.textContent = `${activeSpec.display_name} 供应商卡（${sortedCards.length}）`;
    if (sortedCards.length > 0) {
      gridHost.appendChild(h("div", { class: "supplier-grid" }, sortedCards.map((p) => renderSupplierCard(
        p, activeSpec, data,
        (card) => openWorkbenchForm("edit", { card }),
        (card) => openWorkbenchForm("duplicate", { card })
      ))));
    } else {
      gridHost.appendChild(h("div", { class: "empty" }, [
        h("div", { text: toolCards.length === 0 ? `${activeSpec.display_name} 还没有供应商卡。` : "没有符合搜索条件的供应商卡。" }),
        toolCards.length === 0
          ? h("button", { class: "btn sm primary", text: `+ 给 ${activeSpec.display_name} 添加第一张卡`, onclick: () => openWorkbenchForm("add", { tool: activeTool }) })
          : null,
      ]));
    }
    reportHeight();
  }
  wrap.appendChild(h("div", { class: "row-between" }, [
    h("div", { class: "row", style: "gap:10px" }, [
      gridCountTitle,
      h("div", { class: "seg" }, [
        { id: "default", label: "使用中优先" },
        { id: "provider", label: "按提供方" },
        { id: "name", label: "按名称" },
      ].map((sm) => h("button", {
        class: `seg-btn${workbenchSortMode === sm.id ? " active" : ""}`, text: sm.label,
        onclick: () => { workbenchSortMode = sm.id; draw(); },
      }))),
    ]),
    h("input", {
      class: "input sm", type: "search", value: workbenchSearch, placeholder: "搜索卡名 / 主档 / 模型…",
      style: "width:220px",
      oninput: (e) => {
        workbenchSearch = e.target.value;
        const next = getFilteredSortedCards();
        sortedCards.length = 0;
        sortedCards.push(...next);
        drawGridOnly();
      },
    }),
  ]));
  drawGridOnly();
  wrap.appendChild(gridHost);
  return wrap;
}

function renderKeyLineagePanel(data, agents) {
  const lineage = (data.keys && Array.isArray(data.keys.lineage)) ? data.keys.lineage : [];
  const allRows = [];
  for (const it of lineage) {
    for (const ag of it.agents || []) {
      const models = Array.isArray(ag.models) ? ag.models : [];
      allRows.push({
        key_label: it.label || "",
        key_fingerprint: it.key_fingerprint || "",
        secret_masked: it.secret_masked || "-",
        provider_label: (it.provider_names || []).join(" / ") || "-",
        tool: ag.tool,
        is_active: Boolean(ag.is_active),
        attribution: ag.attribution || "declared",
        models,
        models_text: models.map((m) => m.model).join(" "),
        events: Number(ag.events || 0),
        total_tokens: Number(ag.total_tokens || 0),
        first_day: ag.first_day || "",
        last_day: ag.last_day || "",
      });
    }
  }
  const q = keySearch.trim().toLowerCase();
  const filtered = allRows.filter((r) => {
    if (keyToolFilter !== "all" && r.tool !== keyToolFilter) return false;
    if (!q) return true;
    return `${r.key_label} ${r.key_fingerprint} ${r.secret_masked} ${r.tool} ${r.provider_label} ${r.models_text}`.toLowerCase().includes(q);
  });
  const strictCount = allRows.filter((r) => r.attribution === "strict").length;
  const attribOrder = { strict: 0, inferred: 1, current: 2, active: 3, declared: 4 };
  const attribMeta = {
    strict: { label: "严格归因", cls: "badge-ok" },
    inferred: { label: "同Agent推断", cls: "badge-warn" },
    current: { label: "当前生效", cls: "badge-info" },
    active: { label: "当前生效", cls: "badge-info" },
    declared: { label: "关联声明", cls: "" },
  };
  const wrap = h("div", { style: "display:flex;flex-direction:column;gap:10px" });
  wrap.appendChild(h("div", { class: "small muted", text: `共 ${allRows.length} 条「密钥 × Agent」关系（严格归因 ${strictCount} 条）。严格归因由切换时间轴 + 用量时间区间精确匹配；其余为同 Agent 用量/预设推断。切换或同步 Key 后系统会自动记录指纹时间轴。` }));
  if (!filtered.length) {
    wrap.appendChild(h("div", { class: "empty", text: allRows.length ? "没有符合当前筛选条件的溯源记录。" : "暂无密钥溯源数据（登记 Key 档案并切换使用后将自动生成）。" }));
    return wrap;
  }
  wrap.appendChild(buildTable([
    {
      key: "tool", label: "Agent", sortValue: (r) => r.tool,
      render: (r) => {
        const spec = getAgentSpec(agents, r.tool);
        return h("div", { class: "row", style: "gap:5px" }, [
          h("span", { class: "badge" }, [
            h("span", { class: "agent-dot", style: `width:7px;height:7px;background:${spec.color || "#6366f1"}` }),
            spec.short_name || spec.display_name,
          ]),
          r.is_active ? h("span", { class: "badge badge-ok", text: "当前" }) : null,
        ]);
      },
    },
    {
      key: "key_fingerprint", label: "密钥指纹", cls: "wrap-cell", sortValue: (r) => r.key_fingerprint,
      render: (r) => h("div", { class: "primary-cell" }, [
        h("span", { class: "primary-title", text: r.key_label || r.key_fingerprint || "-" }),
        h("span", { class: "primary-sub mono", text: r.key_label ? `${r.key_fingerprint} · ${r.secret_masked}` : (r.secret_masked || r.key_fingerprint) }),
      ]),
    },
    { key: "provider_label", label: "提供方", cls: "wrap-cell", sortValue: (r) => r.provider_label },
    {
      key: "attribution", label: "归因口径", sortValue: (r) => attribOrder[r.attribution] ?? 9,
      render: (r) => { const m = attribMeta[r.attribution] || attribMeta.declared; return h("span", { class: `badge ${m.cls}`, text: m.label }); },
    },
    {
      key: "models", label: "使用的大模型", sortValue: (r) => r.models_text, cls: "wrap-cell",
      render: (r) => {
        const shown = r.models.slice(0, 8);
        return h("div", { class: "lineage-models" }, [
          ...shown.map((m) => h("span", { class: "badge", title: `${m.model}：${m.events} 事件 / ${m.total_tokens} Token`, text: `${m.model}${m.events > 0 ? ` (${fmtCompact(m.events)})` : ""}` })),
          r.models.length > shown.length ? h("span", { class: "small muted", text: `+${r.models.length - shown.length}` }) : null,
        ]);
      },
    },
    { key: "events", label: "事件数", num: true, sortValue: (r) => r.events, render: (r) => fmtInt(r.events) },
    { key: "total_tokens", label: "总 Token", num: true, sortValue: (r) => r.total_tokens, render: (r) => fmtInt(r.total_tokens) },
    { key: "first_day", label: "首次日期", mono: true, sortValue: (r) => r.first_day, render: (r) => r.first_day || "-" },
    { key: "last_day", label: "末次日期", mono: true, sortValue: (r) => r.last_day, render: (r) => r.last_day || "-" },
  ], filtered, {
    storageKey: "keys-lineage-table",
    defaultSort: [{ key: "tool", dir: "asc" }, { key: "key_fingerprint", dir: "asc" }],
    secondarySort: [{ key: "total_tokens", dir: "desc" }],
  }));
  return wrap;
}


// =========================================================================
// Page 2: 密钥库 ("keys") — N:N 物理密钥主档 + 关联 Agent 卡展开 + 密钥溯源
// =========================================================================
function renderVaultCardsSubTable(a, data, agents, openEditCard) {
  const cards = a.cards || [];
  if (!cards.length) {
    return h("div", { class: "small muted", text: `指纹 ${a.key_fingerprint}：这把 Key 目前还没有绑定任何 Agent 供应商卡，可点右侧「分发…」或到工作台添加供应商卡。` });
  }
  const head = h("thead", {}, h("tr", {}, [
    h("th", { text: "Agent" }), h("th", { text: "卡片显示名" }), h("th", { text: "预设 / 模型" }),
    h("th", { class: "num", text: "优先级" }), h("th", { text: "状态" }), h("th", { class: "actions", text: "卡片操作" }),
  ]));
  const rows = cards.map((c) => {
    const spec = getAgentSpec(agents, c.tool);
    const stCls = c.is_active ? "badge-ok" : (!c.enabled ? "" : "badge-info");
    return h("tr", { class: c.is_active ? "is-active-row" : "" }, [
      h("td", {}, h("span", { class: "badge" }, [
        h("span", { class: "agent-dot", style: `width:7px;height:7px;background:${spec.color || "#6366f1"}` }),
        spec.short_name || spec.display_name,
      ])),
      h("td", { class: "wrap-cell" }, h("div", { class: "primary-cell" }, [
        h("span", { class: "primary-title", text: c.alias }),
        h("span", { class: "primary-sub", text: c.custom_name ? `覆盖名（主档：${a.label}）· ${c.id}` : `跟随主档名 · ${c.id}` }),
      ])),
      h("td", { class: "wrap-cell" }, h("div", { class: "primary-cell" }, [
        h("span", { class: "mono", text: c.preset }),
        h("span", { class: "primary-sub mono", text: c.model || "-" }),
      ])),
      h("td", { class: "num", text: String(c.priority) }),
      h("td", {}, h("span", { class: `badge ${stCls}`, text: c.status_label || "" })),
      h("td", { class: "actions" }, h("div", { class: "row-actions" }, [
        h("button", {
          class: `btn xs${c.is_active ? "" : " primary"}`, text: c.is_active ? "当前使用" : "切换",
          disabled: c.is_active || !c.enabled,
          onclick: () => runCommand("keys-use", { profile_id: c.id }),
        }),
        h("button", { class: "btn xs", text: "编辑", onclick: () => openEditCard(c, a) }),
        h("button", {
          class: "btn xs", text: "复制",
          title: `直接复制一张「${c.alias} 副本」（共享同一 Key），随后可在工作台改卡片显示名`,
          onclick: () => runCommand("keys-card-duplicate", { id: c.id }),
        }),
        h("button", {
          class: "btn xs danger-ghost", text: "移除", disabled: c.is_active,
          title: c.is_active ? "当前生效中的卡不可移除" : "只移除这张供应商卡；密钥库主档和密文槽保留",
          onclick: () => runCommand("keys-delete", { id: c.id }),
        }),
      ])),
    ]);
  });
  return h("div", { class: "table-wrap" }, h("table", {}, [head, h("tbody", {}, rows)]));
}

function renderVaultFormPanel(data, agents, redraw, closeAll) {
  if (vaultCardForm) {
    return renderCardFormPanel(
      data, agents, vaultCardForm,
      redraw,
      closeAll
    );
  }
  if (!vaultForm) return null;
  const f = vaultForm;
  const errorBox = h("div", { class: "agent-err", style: "display:none;margin-top:8px" });
  function showError(msg) { errorBox.textContent = msg; errorBox.style.display = msg ? "block" : "none"; }

  if (f.mode === "newKey") {
    const provs = (data.catalog && data.catalog.providers) || [];
    const labelInp = h("input", { class: "input", type: "text", placeholder: "如 DeepSeek 官方结算B / 火山主号", oninput: (e) => { f.label = e.target.value; } });
    const provSel = h("select", { class: "select", onchange: (e) => { f.provider = e.target.value; } },
      provs.map((p) => h("option", { value: p.id, selected: p.id === f.provider, text: `${p.display_name}（${p.id}）` })));
    const keyInp = h("input", { class: "input", type: "password", autocomplete: "off", placeholder: "粘贴 API Key（输入隐藏）", oninput: (e) => { f.apiKey = e.target.value; } });
    const notesInp = h("input", { class: "input", type: "text", placeholder: "可选备注", oninput: (e) => { f.notes = e.target.value; } });
    return h("div", { class: "card card-form-panel" }, [
      h("div", { class: "row-between", style: "margin-bottom:10px" }, [
        h("h3", { class: "section-title", text: "录入新物理密钥到密钥库" }),
        h("button", { class: "btn xs ghost", text: "取消 ✕", onclick: closeAll }),
      ]),
      h("div", { class: "form-grid" }, [
        h("div", { class: "field" }, [h("label", { class: "field-label", text: "主档别名（结算账号名）" }), labelInp]),
        h("div", { class: "field" }, [h("label", { class: "field-label", text: "提供方" }), provSel]),
        h("div", { class: "field" }, [h("label", { class: "field-label", text: "API Key" }), keyInp]),
        h("div", { class: "field" }, [h("label", { class: "field-label", text: "备注（可选）" }), notesInp]),
      ]),
      h("div", { class: "small muted", style: "margin-top:8px", text: "这里只建密钥库主档（同一物理 Key 自动去重），暂不创建 Agent 卡片；建好后可用「分发…」或到工作台建卡。" }),
      errorBox,
      h("div", { class: "row", style: "margin-top:12px;gap:8px" }, [
        h("button", {
          class: "btn sm primary", text: "存入密钥库",
          onclick: () => {
            if (!f.label.trim()) { showError("请填写主档别名"); return; }
            if (!f.apiKey.trim()) { showError("请填写 API Key"); return; }
            const params = { label: f.label.trim(), provider: f.provider, api_key: f.apiKey.trim() };
            if (f.notes.trim()) params.notes = f.notes.trim();
            closeAll();
            runCommand("keys-account-add", params);
          },
        }),
        h("button", { class: "btn sm", text: "取消", onclick: closeAll }),
      ]),
    ]);
  }

  if (f.mode === "rename") {
    const labelInp = h("input", { class: "input", type: "text", value: f.label, oninput: (e) => { f.label = e.target.value; } });
    const notesInp = h("input", { class: "input", type: "text", value: f.notes, oninput: (e) => { f.notes = e.target.value; } });
    const keyInp = h("input", { class: "input", type: "password", autocomplete: "off", placeholder: "留空保持原 Key 不变", oninput: (e) => { f.apiKey = e.target.value; } });
    return h("div", { class: "card card-form-panel" }, [
      h("div", { class: "row-between", style: "margin-bottom:10px" }, [
        h("h3", { class: "section-title", text: `编辑密钥主档：${f.origLabel}（${f.secretMasked}）` }),
        h("button", { class: "btn xs ghost", text: "取消 ✕", onclick: closeAll }),
      ]),
      h("div", { class: "form-grid" }, [
        h("div", { class: "field" }, [h("label", { class: "field-label", text: "主档别名" }), labelInp, h("div", { class: "field-hint", text: "所有未设专属覆盖名的卡片会自动显示这个新主档名" })]),
        h("div", { class: "field" }, [h("label", { class: "field-label", text: "备注" }), notesInp]),
        h("div", { class: "field" }, [h("label", { class: "field-label", text: "换 Key 值（可选）" }), keyInp, h("div", { class: "field-hint", text: "一旦填入新 Key 保存，本主档下所有绑定的供应商卡都会同步用上新 Key" })]),
      ]),
      errorBox,
      h("div", { class: "row", style: "margin-top:12px;gap:8px" }, [
        h("button", {
          class: "btn sm primary", text: "保存主档修改",
          onclick: () => {
            if (!f.label.trim()) { showError("主档别名不能为空"); return; }
            const params = { fingerprint: f.fp };
            if (f.label.trim() !== f.origLabel) params.label = f.label.trim();
            if (f.notes !== f.origNotes) params.notes = f.notes;
            if (f.apiKey.trim()) params.api_key = f.apiKey.trim();
            if (Object.keys(params).length === 1) { showError("没有修改内容（如需仅改别名，请修改主档别名）"); return; }
            closeAll();
            runCommand("keys-set-alias", params);
          },
        }),
        h("button", { class: "btn sm", text: "取消", onclick: closeAll }),
      ]),
    ]);
  }

  // distribute mode
  const checked = f.checkedTools || {};
  const boxes = agents.map((a) => {
    const hasCard = Number(f.countsByTool && f.countsByTool[a.id] || 0);
    const chk = h("input", {
      type: "checkbox", checked: Boolean(checked[a.id]),
      onchange: (e) => { checked[a.id] = Boolean(e.target.checked); },
    });
    return h("label", { class: "sync-check", title: hasCard ? `${a.display_name} 当前已有 ${hasCard} 张绑定卡（勾选会切换其中匹配预设的卡并应用）` : `${a.display_name} 还没有此 Key 的卡（勾选会自动建卡并应用）` }, [
      chk, h("span", { text: `${a.short_name || a.display_name}${hasCard ? `（已有卡×${hasCard}）` : ""}` }),
    ]);
  });
  const presetInp = h("input", {
    class: "input", type: "text", value: f.presetsText || "",
    placeholder: "可选，如 codex=ds-v4-flash,kimi=ds-v4-flash（留空自动匹配内置预设）",
    oninput: (e) => { f.presetsText = e.target.value; },
  });
  return h("div", { class: "card card-form-panel" }, [
    h("div", { class: "row-between", style: "margin-bottom:10px" }, [
      h("h3", { class: "section-title", text: `分发「${f.label}」（${f.secretMasked}）到 Agent` }),
      h("button", { class: "btn xs ghost", text: "取消 ✕", onclick: closeAll }),
    ]),
    h("div", { class: "field" }, [
      h("label", { class: "field-label", text: "目标 Agent（默认勾选尚未持有这把 Key 的 Agent）" }),
      h("div", { class: "row", style: "gap:14px;padding:6px 0" }, boxes),
    ]),
    h("div", { class: "field", style: "margin-top:8px" }, [
      h("label", { class: "field-label", text: "指定各端预设（可选）" }), presetInp,
      h("div", { class: "field-hint", text: "留空时 Claude 自动用 deepseek-flash[1m]、Codex/Kimi 自动用 deepseek-v4-flash 内置预设，不会合成脏模型名" }),
    ]),
    errorBox,
    h("div", { class: "row", style: "margin-top:12px;gap:8px" }, [
      h("button", {
        class: "btn sm primary", text: "预览分发差异并确认",
        onclick: () => {
          const toolsList = Object.keys(checked).filter((t) => checked[t]);
          if (!toolsList.length) { showError("请至少勾选一个目标 Agent"); return; }
          const params = { fingerprint: f.fp, tools: toolsList };
          if ((f.presetsText || "").trim()) params.presets = f.presetsText.trim();
          closeAll();
          runCommand("keys-distribute", params);
        },
      }),
      h("button", { class: "btn sm", text: "取消", onclick: closeAll }),
    ]),
  ]);
}

function renderKeysPage(data, agents) {
  const wrap = h("div", { class: "page" });
  const accounts = data.keys?.key_accounts || [];
  const profiles = data.keys?.profiles || [];
  const multiSlotCount = Number(data.keys?.multi_slot_group_count || 0);

  const bodyHost = h("div", { style: "display:flex;flex-direction:column;gap:12px" });
  const presentTools = keyPageTab === "lineage"
    ? [...new Set((data.keys?.lineage || []).flatMap((it) => (it.agents || []).map((a) => a.tool)))]
    : [...new Set(accounts.flatMap((a) => Object.keys(a.card_counts_by_tool || {})))];
  if (keyToolFilter !== "all" && !presentTools.includes(keyToolFilter)) keyToolFilter = "all";
  const orderedAgents = agents.filter((a) => presentTools.includes(a.id));

  const toolFilterSeg = h("div", { class: "seg" }, [
    { id: "all", label: `全部 (${keyPageTab === "lineage" ? (data.keys?.lineage || []).length : accounts.length})` },
    ...orderedAgents.map((a) => {
      const cnt = keyPageTab === "lineage"
        ? (data.keys?.lineage || []).filter((it) => (it.agents || []).some((ag) => ag.tool === a.id)).length
        : accounts.filter((a2) => (a2.card_counts_by_tool || {})[a.id]).length;
      return { id: a.id, label: `${a.short_name || a.display_name} (${cnt})` };
    }),
  ].map((item) => h("button", {
    class: `seg-btn${keyToolFilter === item.id ? " active" : ""}`,
    text: item.label,
    onclick: () => { keyToolFilter = item.id; draw(); },
  })));

  function closeAllForms() { vaultForm = null; vaultCardForm = null; draw(); }
  function redrawForms() { draw(); }

  function openEditCardFromVault(c, a) {
    vaultForm = null;
    // enrich edit card fields if sub-table card summary lacks account_label/priority details
    const full = profiles.find((p) => p.id === c.id) || c;
    vaultCardForm = newCardFormState(data, "edit", { card: full });
    draw();
  }

  function drawBodyOnly() {
    while (bodyHost.firstChild) bodyHost.removeChild(bodyHost.firstChild);
    const formPanel = renderVaultFormPanel(data, agents, redrawForms, closeAllForms);
    if (formPanel) bodyHost.appendChild(formPanel);

    if (keyPageTab === "lineage") {
      bodyHost.appendChild(renderKeyLineagePanel(data, agents));
      reportHeight();
      return;
    }

    const q = keySearch.trim().toLowerCase();
    const filtered = accounts.filter((a) => {
      const counts = a.card_counts_by_tool || {};
      if (keyToolFilter !== "all" && !counts[keyToolFilter]) return false;
      if (!q) return true;
      const hay = `${a.label} ${a.key_fingerprint} ${a.provider_name || ""} ${a.secret_masked} ${a.notes || ""} ${(a.cards || []).map((c) => `${c.alias} ${c.preset} ${c.model}`).join(" ")}`.toLowerCase();
      return hay.includes(q);
    });

    if (!filtered.length) {
      bodyHost.appendChild(h("div", {
        class: "empty",
        text: accounts.length === 0 ? "密钥库暂无主档。点击右上角「+ 录入新 Key」或「自动发现导入」。" : "没有符合当前筛选条件的密钥主档。",
      }));
      reportHeight();
      return;
    }

    const rows = filtered.map((a) => ({ ...a, _expanded: Boolean(vaultExpandedFps[a.key_fingerprint]) }));
    bodyHost.appendChild(buildTable([
      {
        key: "label", label: "主别名（结算账号）", cls: "wrap-cell", sortValue: (a) => a.label || "",
        render: (a) => h("div", { class: "primary-cell" }, [
          h("span", { class: "primary-title", text: a.label || "-" }),
          h("span", { class: "primary-sub", text: a.notes ? `${a.notes} · 指纹 ${(a.key_fingerprint || "").slice(0, 8)}` : `指纹 ${(a.key_fingerprint || "").slice(0, 10)}…` }),
        ]),
      },
      {
        key: "secret_masked", label: "脱敏密钥", mono: true, sortValue: (a) => a.secret_masked || "",
        render: (a) => h("div", { class: "primary-cell" }, [
          h("span", { class: "mono", text: a.secret_masked || "未设置" }),
          a.has_secret ? null : h("span", { class: "primary-sub", text: "缺密钥值" }),
        ]),
      },
      { key: "provider_name", label: "提供方", cls: "wrap-cell", sortValue: (a) => a.provider_name || a.provider || "" },
      {
        key: "agents_cards", label: "已关联 Agent 卡", cls: "wrap-cell", sortValue: (a) => Object.keys(a.card_counts_by_tool || {}).length,
        render: (a) => {
          const counts = a.card_counts_by_tool || {};
          const ts = agents.filter((ag) => counts[ag.id]);
          if (!ts.length) return h("span", { class: "small muted", text: "未建卡" });
          return h("div", { class: "chip-row" }, ts.map((ag) => h("span", {
            class: "badge", title: `${ag.display_name} 下有 ${counts[ag.id]} 张供应商卡使用这把 Key`,
          }, [
            h("span", { class: "agent-dot", style: `width:6px;height:6px;background:${ag.color || "#6366f1"}` }),
            `${ag.short_name || ag.display_name} ×${counts[ag.id]}`,
          ])));
        },
      },
      {
        key: "active_tools", label: "当前生效于", cls: "wrap-cell", sortValue: (a) => (a.active_tools || []).join(","),
        render: (a) => {
          const list = a.active_tools || [];
          if (!list.length) return h("span", { class: "small muted", text: "未生效" });
          return h("div", { class: "chip-row" }, list.map((t) => {
            const ag = getAgentSpec(agents, t);
            return h("span", { class: "badge badge-ok", text: `${ag.short_name || t} 使用中` });
          }));
        },
      },
      { key: "card_count", label: "卡数", num: true, sortValue: (a) => Number(a.card_count || 0) },
      {
        key: "actions", label: "操作", cls: "actions", sortable: false,
        render: (a, ctx) => h("div", { class: "row-actions" }, [
          h("button", {
            class: "btn xs", text: "别名/换Key", title: "改主档别名（跟随它的卡自动改名）、备注，或统一换 Key 值",
            onclick: () => {
              vaultCardForm = null;
              vaultForm = {
                mode: "rename", fp: a.key_fingerprint, label: a.label || "", origLabel: a.label || "",
                notes: a.notes || "", origNotes: a.notes || "", secretMasked: a.secret_masked || "", apiKey: "",
              };
              draw();
            },
          }),
          h("button", {
            class: "btn xs primary", text: "分发…", title: "把这把 Key 一键应用到多个 Agent（自动建缺失的卡并切换生效）",
            onclick: () => {
              vaultCardForm = null;
              const checkedTools = {};
              for (const ag of agents) {
                checkedTools[ag.id] = !(a.card_counts_by_tool || {})[ag.id];
              }
              vaultForm = {
                mode: "distribute", fp: a.key_fingerprint, label: a.label, secretMasked: a.secret_masked,
                checkedTools, countsByTool: a.card_counts_by_tool || {}, presetsText: "",
              };
              draw();
            },
          }),
          h("button", {
            class: "btn xs ghost", text: a._expanded ? "收起" : `展开 (${a.card_count || 0})`,
            onclick: () => {
              const next = !vaultExpandedFps[a.key_fingerprint];
              vaultExpandedFps[a.key_fingerprint] = next;
              a._expanded = next;
              ctx.refresh();
              reportHeight();
            },
          }),
        ]),
      },
    ], rows, {
      storageKey: "key-vault-table",
      defaultSort: [{ key: "label", dir: "asc" }],
      renderExpanded: (a) => renderVaultCardsSubTable(a, data, agents, openEditCardFromVault),
    }));
    reportHeight();
  }

  wrap.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "密钥库" }),
      h("div", { class: "page-sub", text: `${accounts.length} 把物理密钥主档 · ${profiles.length} 张 Agent 供应商卡（N:N：一把 Key 可分发给多个 Agent，同一 Agent 也可挂多把同厂商不同结算 Key）` }),
    ]),
    h("div", { class: "row" }, [
      h("button", {
        class: "btn sm primary", text: "+ 录入新 Key",
        onclick: () => {
          vaultCardForm = null;
          const provs = (data.catalog && data.catalog.providers) || [];
          vaultForm = { mode: "newKey", label: "", provider: provs[0]?.id || "deepseek", apiKey: "", notes: "" };
          draw();
        },
      }),
      h("button", { class: "btn sm", text: "自动发现导入", onclick: () => runCommand("keys-discover", {}) }),
      h("button", {
        class: "btn sm", text: "统一密文槽位",
        title: "把同一物理 Key 的多个 DPAPI 密文槽合并为一个共享槽并清理孤儿槽（绝不删除任何供应商卡，自动备份）",
        style: multiSlotCount > 0 ? "border-color:var(--warn-border)" : "",
        onclick: () => runCommand("keys-dedupe", {}),
      }),
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => runCommand(currentCommand, {}) }),
    ]),
  ]));
  wrap.appendChild(h("div", { class: "seg" }, [
    { id: "keys", label: `密钥库 (${accounts.length})` },
    { id: "lineage", label: "密钥溯源（密钥 → Agent → 模型）" },
  ].map((t) => h("button", {
    class: `seg-btn${keyPageTab === t.id ? " active" : ""}`,
    text: t.label,
    onclick: () => {
      if (keyPageTab !== t.id) {
        vaultForm = null;
        vaultCardForm = null;
      }
      keyPageTab = t.id;
      draw();
    },
  }))));
  wrap.appendChild(h("div", { class: "row-between" }, [
    toolFilterSeg,
    h("input", {
      class: "input sm", type: "search", value: keySearch,
      placeholder: keyPageTab === "lineage" ? "搜索指纹 / 别名 / Agent / 模型…" : "搜索主别名 / 提供方 / 备注 / 卡片…",
      style: "width:270px",
      oninput: (e) => { keySearch = e.target.value; drawBodyOnly(); },
    }),
  ]));
  drawBodyOnly();
  wrap.appendChild(bodyHost);
  wrap.appendChild(renderCredsSection(data));
  return wrap;
}

function renderCredsSection(data) {
  const creds = data.creds || {};
  const credItems = Array.isArray(creds.items) ? creds.items : [];
  const credSection = h("div", { class: "card", style: "display:flex;flex-direction:column;gap:10px" }, [
    h("div", { class: "row-between" }, [
      h("div", {}, [
        h("h3", { class: "section-title", text: "凭据到期登记（ADO PAT / ClientSecret / 证书）" }),
        h("div", { class: "small muted", text: "仅保存到期元数据与续期指引，不保存任何明文凭据；过期/即将到期将在工作台与 doctor 告警。" }),
      ]),
      h("button", {
        class: "btn sm",
        text: "+ 登记凭据",
        onclick: () => navigateCommand("creds-health-add", {}),
      }),
    ]),
  ]);
  if (credItems.length > 0) {
    credSection.appendChild(buildTable([
      {
        key: "label", label: "名称 / ID", cls: "wrap-cell",
        render: (r) => h("div", { class: "primary-cell" }, [
          h("span", { class: "primary-title", text: r.label || r.id }),
          h("span", { class: "primary-sub mono", text: r.id }),
        ]),
      },
      { key: "kind_label", label: "类型" },
      { key: "customer", label: "客户/项目", cls: "wrap-cell" },
      { key: "expires_on", label: "到期日", mono: true },
      {
        key: "status", label: "状态",
        render: (r) => {
          const st = String(r.status || "");
          const cls = (st === "expired" || st === "invalid") ? "badge-danger" : (st === "expiring" ? "badge-warn" : "badge-ok");
          return h("span", { class: `badge ${cls}`, text: r.message || st });
        },
      },
      { key: "renew_hint", label: "续期指引", cls: "wrap-cell small muted" },
      {
        key: "actions", label: "操作", cls: "actions", sortable: false,
        render: (r) => h("div", { class: "row-actions" }, [
          h("button", {
            class: "btn xs",
            text: "更新",
            onclick: () => navigateCommand("creds-health-update", {
              id: r.id,
              expires: r.expires_on || "",
              label: r.label || "",
              customer: r.customer || "",
              hint: r.renew_hint || "",
              git_check: r.git_check_url || "",
            }),
          }),
          h("button", {
            class: "btn xs danger-ghost",
            text: "移除",
            onclick: () => runCommand("creds-health-remove", { id: r.id }),
          }),
        ]),
      },
    ], credItems, { storageKey: "keys-creds-table", defaultSort: { key: "expires_on", dir: "asc" } }));
  } else {
    credSection.appendChild(h("div", {
      class: "empty",
      text: "尚未登记到期凭据。点击右上角「+ 登记凭据」追踪 ADO PAT、Dataverse ClientSecret 或 .pfx 证书有效期。",
    }));
  }
  return credSection;
}

// =========================================================================
// Page 3: 模型管理 ("models") — 经典列表 → 跳转 添加/移除/同步
// =========================================================================
function renderModelsPage(data, agents) {
  const wrap = h("div", { class: "page" });
  const presetsMap = data.catalog?.presets || {};
  const tools = data.tools || [];
  if (!agents.some((a) => a.id === modelToolFilter)) modelToolFilter = agents[0]?.id || "claude";

  const activeToolStatus = tools.find((t) => t.tool === modelToolFilter) || {};
  const currentList = presetsMap[modelToolFilter] || [];

  wrap.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "模型管理" }),
      h("div", { class: "page-sub", text: `${getAgentSpec(agents, modelToolFilter).display_name} 共 ${currentList.length} 个模型预设 · 当前使用：${activeToolStatus.primary_model || "-"}` }),
    ]),
    h("div", { class: "row" }, [
      h("button", {
        class: "btn sm primary", text: "+ 添加模型",
        onclick: () => navigateCommand("models-add", { tool: modelToolFilter }),
      }),
      h("button", {
        class: "btn sm", text: "自动同步模型",
        onclick: () => runCommand("models-sync", { tool: modelToolFilter }),
      }),
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => runCommand(currentCommand, {}) }),
    ]),
  ]));

  const listHost = h("div");
  const drawList = () => {
    while (listHost.firstChild) listHost.removeChild(listHost.firstChild);
    const q = modelSearch.trim().toLowerCase();
    const filtered = currentList.filter((ps) => {
      if (!q) return true;
      return `${ps.name} ${ps.model} ${ps.provider} ${ps.provider_name} ${ps.description || ""}`.toLowerCase().includes(q);
    });
    if (filtered.length === 0) {
      listHost.appendChild(h("div", { class: "empty", text: "当前筛选下暂无模型预设。点击「+ 添加模型」或「自动同步模型」。" }));
      reportHeight();
      return;
    }
    const rows = filtered.map((ps) => {
      const isActive = activeToolStatus.matched_preset === ps.name;
      return { ...ps, _isActive: isActive, _rowClass: isActive ? "is-active-row" : "" };
    });
    listHost.appendChild(buildTable([
      {
        key: "name", label: "预设名", cls: "wrap-cell",
        render: (r) => h("div", { class: "row", style: "gap:6px" }, [
          h("span", { class: "primary-title mono", text: r.name }),
          r._isActive ? h("span", { class: "badge badge-ok", text: "当前" }) : null,
          r.is_1m ? h("span", { class: "badge badge-info", text: "1M" }) : null,
          r.is_builtin
            ? h("span", { class: "badge", text: "内置" })
            : h("span", { class: "badge badge-warn", text: "自定义" }),
        ]),
      },
      { key: "provider_name", label: "提供方", cls: "wrap-cell" },
      { key: "model", label: "模型 ID", cls: "wrap-cell mono" },
      { key: "description", label: "说明", cls: "wrap-cell small muted" },
      {
        key: "actions", label: "操作", cls: "actions", sortable: false,
        render: (r) => h("div", { class: "row-actions" }, [
          h("button", {
            class: `btn xs${r._isActive ? "" : " primary"}`,
            text: r._isActive ? "重新应用" : "切换使用",
            onclick: () => runCommand("use", { tool: modelToolFilter, preset: r.name }),
          }),
          !r.is_builtin
            ? h("button", {
                class: "btn xs danger-ghost", text: "移除",
                onclick: () => runCommand("models-remove", { tool: modelToolFilter, name: r.name }),
              })
            : null,
        ]),
      },
    ], rows, {
      storageKey: "models-presets-table",
      defaultSort: [{ key: "provider_name", dir: "asc" }, { key: "name", dir: "asc" }],
    }));
    reportHeight();
  };

  wrap.appendChild(h("div", { class: "row-between" }, [
    h("div", { class: "seg" }, agents.map((a) => h("button", {
      class: `seg-btn${modelToolFilter === a.id ? " active" : ""}`,
      text: `${a.short_name || a.display_name} (${(presetsMap[a.id] || []).length})`,
      onclick: () => { modelToolFilter = a.id; draw(); },
    }))),
    h("input", {
      class: "input sm", type: "search", value: modelSearch,
      placeholder: "搜索预设 / 模型 ID / 提供方…", style: "width:220px",
      oninput: (e) => { modelSearch = e.target.value; drawList(); },
    }),
  ]));
  drawList();
  wrap.appendChild(listHost);
  return wrap;
}

// =========================================================================
// Page 4: 用量与报表 ("usage")
// =========================================================================
function niceMax(maxVal, tickCount) {
  if (!(maxVal > 0)) return { max: 4, step: 1 };
  const rawStep = maxVal / tickCount;
  const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const norm = rawStep / mag;
  const stepNorm = norm <= 1 ? 1 : (norm <= 2 ? 2 : (norm <= 2.5 ? 2.5 : (norm <= 5 ? 5 : 10)));
  const step = stepNorm * mag;
  return { max: Math.ceil(maxVal / step) * step, step };
}

function renderDailyChart(container, days, todayDate) {
  const W = 860, H = 256, padL = 56, padR = 16, padT = 22, padB = 34;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const n = Math.max(1, days.length);
  const maxVal = Math.max(0, ...days.map((d) => Number(d.total_tokens || 0)));
  const avgVal = days.length > 0 ? days.reduce((a, d) => a + Number(d.total_tokens || 0), 0) / days.length : 0;
  const { max: niceTop, step } = niceMax(maxVal, 4);
  const tickCount = Math.round(niceTop / step);

  if (chartMode === "stacked") {
    container.appendChild(h("div", { class: "legend" }, [
      h("span", { class: "legend-item" }, [h("span", { class: "legend-swatch", style: "background:var(--viz-input)" }), "输入(非缓存)"]),
      h("span", { class: "legend-item" }, [h("span", { class: "legend-swatch", style: "background:var(--viz-cache-read)" }), "缓存读"]),
      h("span", { class: "legend-item" }, [h("span", { class: "legend-swatch", style: "background:var(--viz-cache-write)" }), "缓存写"]),
      h("span", { class: "legend-item" }, [h("span", { class: "legend-swatch", style: "background:var(--viz-output)" }), "输出"]),
    ]));
  }

  const svgNS = "http://www.w3.org/2000/svg";
  const s = (tag, attrs) => {
    const node = document.createElementNS(svgNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, String(v));
    return node;
  };
  const svg = s("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `近 ${n} 天每日 Token 消耗` });

  for (let i = 0; i <= tickCount; i++) {
    const val = step * i;
    const y = padT + plotH - (val / niceTop) * plotH;
    svg.appendChild(s("line", { x1: padL, x2: padL + plotW, y1: y, y2: y, class: "grid" }));
    const label = s("text", { x: padL - 8, y: y + 4, "text-anchor": "end" });
    label.textContent = fmtCompact(val);
    svg.appendChild(label);
  }
  if (days.length > 1 && avgVal > 0 && niceTop > 0) {
    const avgY = padT + plotH - (avgVal / niceTop) * plotH;
    svg.appendChild(s("line", { x1: padL, x2: padL + plotW, y1: avgY, y2: avgY, class: "avg-line" }));
    const avgTxt = s("text", { x: padL + plotW - 2, y: Math.max(padT + 10, avgY - 4), "text-anchor": "end", class: "avg-lbl" });
    avgTxt.textContent = `日均 ${fmtCompact(avgVal)}`;
    svg.appendChild(avgTxt);
  }

  const slotW = plotW / n;
  const barW = Math.max(2, Math.min(26, slotW - Math.max(2, slotW * 0.24)));
  const labelEvery = Math.max(1, Math.ceil(n / 8));
  const maxIndex = days.reduce((best, d, i) => (Number(d.total_tokens || 0) > Number(days[best]?.total_tokens || 0) ? i : best), 0);

  const wrapper = h("div", { class: "chart-wrap" });
  const tooltip = h("div", { class: "viz-tooltip", style: "display:none" });
  wrapper.appendChild(svg);
  wrapper.appendChild(tooltip);

  const barGroups = [];
  days.forEach((d, i) => {
    const val = Number(d.total_tokens || 0);
    const slotX = padL + slotW * i;
    const barH = niceTop > 0 ? (val / niceTop) * plotH : 0;
    const x = slotX + (slotW - barW) / 2;
    const y = padT + plotH - barH;
    const groupEls = [];
    if (val > 0) {
      if (chartMode === "stacked") {
        const segs = [
          { v: Number(d.input_tokens || 0), cls: "bar-input" },
          { v: Number(d.cache_read_tokens || 0), cls: "bar-cache-read" },
          { v: Number(d.cache_write_tokens || 0), cls: "bar-cache-write" },
          { v: Number(d.output_tokens || 0), cls: "bar-output" },
        ].filter((seg) => seg.v > 0);
        let cursorY = padT + plotH;
        segs.forEach((seg, si) => {
          const sh = (seg.v / niceTop) * plotH;
          const sy = cursorY - sh;
          cursorY = sy;
          const isTop = si === segs.length - 1;
          const node = (isTop && sh > 2)
            ? s("path", { d: `M ${x} ${sy + sh} L ${x} ${sy + Math.min(4, barW / 2, sh)} Q ${x} ${sy} ${x + Math.min(4, barW / 2, sh)} ${sy} L ${x + barW - Math.min(4, barW / 2, sh)} ${sy} Q ${x + barW} ${sy} ${x + barW} ${sy + Math.min(4, barW / 2, sh)} L ${x + barW} ${sy + sh} Z`, class: `bar ${seg.cls}` })
            : s("rect", { x, y: sy, width: barW, height: Math.max(0.5, sh), class: `bar ${seg.cls}` });
          svg.appendChild(node);
          groupEls.push(node);
        });
      } else {
        const r = Math.min(4, barW / 2, barH);
        const bar = s("path", { d: `M ${x} ${y + barH} L ${x} ${y + r} Q ${x} ${y} ${x + r} ${y} L ${x + barW - r} ${y} Q ${x + barW} ${y} ${x + barW} ${y + r} L ${x + barW} ${y + barH} Z`, class: "bar bar-total" });
        svg.appendChild(bar);
        groupEls.push(bar);
      }
    }
    barGroups[i] = groupEls;
    if (i === maxIndex && val > 0) {
      const lbl = s("text", { x: x + barW / 2, y: Math.max(12, y - 5), "text-anchor": "middle", class: "lbl" });
      lbl.textContent = fmtCompact(val);
      svg.appendChild(lbl);
    }
    if (i % labelEvery === 0 || i === n - 1) {
      const xl = s("text", { x: slotX + slotW / 2, y: padT + plotH + 16, "text-anchor": "middle" });
      xl.textContent = String(d.date || "").slice(5);
      svg.appendChild(xl);
    }
    if (todayDate && d.date === todayDate) {
      svg.appendChild(s("circle", { cx: slotX + slotW / 2, cy: padT + plotH + 25, r: 2.5, class: "today-dot" }));
    }
    const hit = s("rect", { x: slotX, y: padT, width: slotW, height: plotH, class: "hit", tabindex: "0" });
    const show = (clientX) => {
      for (const el of barGroups[i] || []) el.classList.add("is-hover");
      while (tooltip.firstChild) tooltip.removeChild(tooltip.firstChild);
      tooltip.appendChild(h("div", { class: "t-title", text: `${d.date}${todayDate && d.date === todayDate ? " · 今日" : ""}` }));
      for (const [k, v] of [
        ["总 Token", fmtInt(d.total_tokens)], ["事件数", fmtInt(d.events)],
        ["输入(非缓存)", fmtInt(d.input_tokens)], ["缓存读", fmtInt(d.cache_read_tokens)],
        ["缓存写", fmtInt(d.cache_write_tokens)], ["输出", fmtInt(d.output_tokens)],
        ["命中率", fmtPct(d.cache_hit_rate)], ["估算成本", d.cost_label || "未配置价格"],
      ]) tooltip.appendChild(h("div", { class: "t-row" }, [h("span", { class: "t-k", text: k }), h("span", { text: v })]));
      tooltip.style.display = "block";
      const wrapRect = wrapper.getBoundingClientRect();
      const svgRect = svg.getBoundingClientRect();
      const scale = svgRect.width / W;
      const tipW = tooltip.offsetWidth || 200, tipH = tooltip.offsetHeight || 150;
      const anchorX = typeof clientX === "number" ? (clientX - wrapRect.left) : (slotX + slotW / 2) * scale;
      const left = Math.max(4, Math.min(wrapRect.width - tipW - 4, anchorX + 14 + tipW + 4 > wrapRect.width ? anchorX - tipW - 14 : anchorX + 14));
      const barTopPx = svgRect.top - wrapRect.top + y * scale;
      const top = barTopPx - tipH - 8 < 4 ? Math.min(Math.max(4, svgRect.height - tipH - 4), barTopPx + 10) : barTopPx - tipH - 8;
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${Math.max(4, top)}px`;
    };
    const hide = () => {
      for (const el of barGroups[i] || []) el.classList.remove("is-hover");
      tooltip.style.display = "none";
    };
    hit.addEventListener("pointerenter", (e) => show(e.clientX));
    hit.addEventListener("pointermove", (e) => show(e.clientX));
    hit.addEventListener("pointerleave", hide);
    hit.addEventListener("focus", () => show(undefined));
    hit.addEventListener("blur", hide);
    svg.appendChild(hit);
  });
  container.appendChild(wrapper);
}

function renderUsagePage(data, agents) {
  const wrap = h("div", { class: "page" });
  const usage = data.usage || {};
  const days = usage.days || [];
  const today = usage.today || {};
  const totals = usage.range_totals || {};
  const profiles = data.keys?.profiles || [];

  wrap.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "用量与报表" }),
      h("div", { class: "page-sub", text: `区间 ${data.date_from} ~ ${data.date_to} · 仅统计本地 Token 计数（含 Claude / Codex / Kimi）` }),
    ]),
    h("div", { class: "row" }, [
      h("div", { class: "seg" }, [7, 14, 30, 90].map((d) => h("button", {
        class: `seg-btn${currentRange === d ? " active" : ""}`, text: `近 ${d} 天`,
        onclick: () => {
          if (currentRange === d) return;
          currentRange = d;
          runCommand("usage-view", { days: d });
        },
      }))),
      h("button", {
        class: "btn sm primary", text: "生成 HTML 报表",
        onclick: () => runCommand("report", { date_from: data.date_from, date_to: data.date_to }),
      }),
      h("button", {
        class: "btn sm", text: "导出 CSV",
        onclick: () => runCommand("export-usage", { by: "detail", date_from: data.date_from, date_to: data.date_to }),
      }),
      h("button", {
        class: "btn sm ghost", text: "配置单价",
        onclick: () => navigateCommand("price-set", {}),
      }),
    ]),
  ]));

  const rangeTotal = Number(totals.total_tokens || 0);
  const dailyAvg = days.length > 0 ? rangeTotal / days.length : 0;
  const todayTokens = Number(today.total_tokens || 0);
  let deltaBadge = null;
  if (dailyAvg > 0) {
    const pct = ((todayTokens - dailyAvg) / dailyAvg) * 100;
    deltaBadge = h("span", { class: `badge ${pct > 30 ? "badge-warn" : "badge-info"}`, text: `较日均 ${pct >= 0 ? "+" : ""}${pct.toFixed(0)}%` });
  }
  wrap.appendChild(h("div", { class: "grid-kpi" }, [
    h("div", { class: "card kpi-card" }, [
      h("div", { class: "kpi-label" }, [h("span", { text: "今日 Token" }), deltaBadge]),
      h("div", { class: "kpi-value", text: fmtInt(todayTokens) }),
      h("div", { class: "kpi-sub", text: `事件 ${fmtInt(today.events)} · 成本 ${today.cost_label || "未配置价格"}` }),
    ]),
    h("div", { class: "card kpi-card" }, [
      h("div", { class: "kpi-label", text: `近 ${days.length} 天总 Token` }),
      h("div", { class: "kpi-value", text: fmtInt(rangeTotal) }),
      h("div", { class: "kpi-sub", text: `日均 ${fmtCompact(dailyAvg)} · 成本 ${totals.cost_label || "未配置价格"}` }),
    ]),
    h("div", { class: "card kpi-card" }, [
      h("div", { class: "kpi-label", text: "缓存命中率" }),
      h("div", { class: "kpi-value", text: fmtPct(totals.cache_hit_rate) }),
      h("div", { class: "kpi-sub", text: `读 ${fmtCompact(totals.cache_read_tokens)} · 写 ${fmtCompact(totals.cache_write_tokens)}` }),
    ]),
    h("div", { class: "card kpi-card" }, [
      h("div", { class: "kpi-label", text: "已配置 Agent / Key" }),
      h("div", { class: "kpi-value", text: `${(data.tools || []).filter((t) => t.exists).length} / ${profiles.length}` }),
      h("div", { class: "kpi-sub", text: `启用 Key ${profiles.filter((p) => p.enabled && p.has_secret).length} 个` }),
    ]),
  ]));

  const chartCard = h("div", { class: "card" }, [
    h("div", { class: "section-head" }, [
      h("h3", { class: "section-title", text: "每日 Token 消耗趋势" }),
      h("div", { class: "seg" }, [
        h("button", { class: `seg-btn${chartMode === "total" ? " active" : ""}`, text: "总 Token", onclick: () => { chartMode = "total"; draw(); } }),
        h("button", { class: `seg-btn${chartMode === "stacked" ? " active" : ""}`, text: "结构拆分", onclick: () => { chartMode = "stacked"; draw(); } }),
      ]),
    ]),
  ]);
  if (days.length > 0) renderDailyChart(chartCard, days, data.today);
  else chartCard.appendChild(h("div", { class: "empty", text: "当前区间暂无用量记录。" }));

  chartCard.appendChild(h("details", { class: "panel", style: "margin-top:12px", ontoggle: () => reportHeight() }, [
    h("summary", { text: `逐日明细表（${days.length} 天）` }),
    h("div", { class: "panel-body", style: "padding:10px" }, buildTable([
      { key: "date", label: "日期", mono: true },
      { key: "events", label: "事件", num: true, render: (d) => fmtInt(d.events) },
      { key: "input_tokens", label: "输入", num: true, render: (d) => fmtInt(d.input_tokens) },
      { key: "cache_read_tokens", label: "缓存读", num: true, render: (d) => fmtInt(d.cache_read_tokens) },
      { key: "cache_write_tokens", label: "缓存写", num: true, render: (d) => fmtInt(d.cache_write_tokens) },
      { key: "output_tokens", label: "输出", num: true, render: (d) => fmtInt(d.output_tokens) },
      { key: "total_tokens", label: "总 Token", num: true, render: (d) => fmtInt(d.total_tokens) },
      { key: "cache_hit_rate", label: "命中率", num: true, render: (d) => fmtPct(d.cache_hit_rate) },
      { key: "cost", label: "估算成本", num: true, sortValue: (d) => (d.cost === undefined || d.cost === null ? null : Number(d.cost)), render: (d) => d.cost_label || "未配置价格" },
    ], days.map((d) => ({ ...d })), {
      storageKey: "usage-daily-table",
      defaultSort: { key: "date", dir: "desc" },
    })),
  ]));
  wrap.appendChild(chartCard);

  const dimMeta = {
    tool: { label: "按 Agent 工具", firstCol: "Agent 工具", rows: usage.by_tool || [] },
    model: { label: "按模型", firstCol: "模型", rows: usage.by_model || [] },
    project: { label: "按项目", firstCol: "项目", rows: usage.by_project || [] },
  };
  const activeDim = dimMeta[breakdownDim] || dimMeta.tool;
  const breakRows = activeDim.rows.map((r) => {
    const rawTot = Number(r.total_tokens || 0);
    return {
      ...r,
      _label: breakdownDim === "tool" ? getAgentSpec(agents, r.key).display_name : r.key,
      _pct: rangeTotal > 0 ? (rawTot / rangeTotal) * 100 : 0,
    };
  });
  wrap.appendChild(h("div", { class: "card" }, [
    h("div", { class: "section-head" }, [
      h("h3", { class: "section-title", text: "用量构成分析" }),
      h("div", { class: "seg" }, Object.entries(dimMeta).map(([id, m]) => h("button", {
        class: `seg-btn${breakdownDim === id ? " active" : ""}`, text: m.label,
        onclick: () => { breakdownDim = id; draw(); },
      }))),
    ]),
    breakRows.length > 0
      ? buildTable([
          { key: "key", label: activeDim.firstCol, cls: "wrap-cell", sortValue: (r) => r._label, render: (r) => r._label },
          { key: "events", label: "事件", num: true, render: (r) => fmtInt(r.events) },
          { key: "input_tokens", label: "输入", num: true, render: (r) => fmtInt(r.input_tokens) },
          { key: "cache_read_tokens", label: "缓存读", num: true, render: (r) => fmtInt(r.cache_read_tokens) },
          { key: "cache_write_tokens", label: "缓存写", num: true, render: (r) => fmtInt(r.cache_write_tokens) },
          { key: "output_tokens", label: "输出", num: true, render: (r) => fmtInt(r.output_tokens) },
          { key: "total_tokens", label: "总 Token", num: true, render: (r) => fmtInt(r.total_tokens) },
          {
            key: "share", label: "占比", num: true, sortValue: (r) => r._pct,
            render: (r) => h("div", { class: "share-cell" }, [
              h("div", { class: "share-track" }, h("div", { class: "share-fill", style: `width:${Math.min(100, Math.max(0, r._pct)).toFixed(1)}%` })),
              h("span", { text: `${r._pct.toFixed(1)}%` }),
            ]),
          },
          { key: "cost", label: "估算成本", num: true, sortValue: (r) => (r.cost === undefined || r.cost === null ? null : Number(r.cost)), render: (r) => r.cost_label || "未配置价格" },
        ], breakRows, { storageKey: "usage-breakdown-table", defaultSort: { key: "total_tokens", dir: "desc" } })
      : h("div", { class: "empty", text: "当前维度暂无用量记录。" }),
    (usage.unpriced_models || []).length > 0
      ? h("div", { class: "small muted", style: "margin-top:8px", text: `未配置单价的模型：${usage.unpriced_models.join("、")}` })
      : null,
  ]));
  return wrap;
}

// =========================================================================
// Main Dispatcher (single focused page per sidebar entry)
// =========================================================================
function draw() {
  if (!currentData) return;
  const agents = getAgentSpecs(currentData);
  while (root.firstChild) root.removeChild(root.firstChild);

  if (currentView === "keys") root.appendChild(renderKeysPage(currentData, agents));
  else if (currentView === "models") root.appendChild(renderModelsPage(currentData, agents));
  else if (currentView === "usage") root.appendChild(renderUsagePage(currentData, agents));
  else root.appendChild(renderAgentsPage(currentData, agents));

  reportHeight();
}

window.addEventListener("message", (evt) => {
  const msg = evt.data;
  if (!msg) return;
  if (msg.type === "theme" && (msg.theme === "dark" || msg.theme === "light")) {
    document.documentElement.setAttribute("data-theme", msg.theme);
    return;
  }
  if (msg.type !== "render") return;
  if (msg.theme === "dark" || msg.theme === "light") {
    document.documentElement.setAttribute("data-theme", msg.theme);
  }
  if (msg.view) currentView = String(msg.view);
  if (msg.command) currentCommand = String(msg.command);
  currentData = msg.data || null;
  if (currentData) {
    const count = (currentData.usage?.days || []).length;
    currentRange = Number(currentData.days) > 0 ? Number(currentData.days) : (count || currentRange);
  }
  draw();
});

window.addEventListener("resize", reportHeight);
