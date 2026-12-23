// Pure DOM builder helpers (text nodes only) and universal ExecutionResult renderer.

import { buildCommandPreview, formatArgv } from "./command_preview.js";
import { icon } from "./icons.js";

export function el(tag, attrs = {}, children = []) {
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
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === undefined || child === null || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

export function getByDotPath(data, dotPath) {
  if (!dotPath) return data;
  let cur = data;
  for (const part of String(dotPath).split(".")) {
    if (cur && typeof cur === "object" && part in cur) cur = cur[part];
    else return undefined;
  }
  return cur;
}

export function formatBytes(bytes) {
  if (typeof bytes !== "number" || Number.isNaN(bytes)) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

export function statusBadgeMeta(status, badge) {
  if (badge === "preview") return { cls: "badge-info", label: "预览" };
  switch (status) {
    case "ok": return { cls: "badge-ok", label: badge ? `成功 (${badge})` : "成功" };
    case "warning": return { cls: "badge-warn", label: "警告" };
    case "failed": return { cls: "badge-danger", label: "失败" };
    case "timeout": return { cls: "badge-danger", label: "超时" };
    case "canceled": return { cls: "badge-neutral", label: "已取消" };
    case "running": return { cls: "badge-info", label: "运行中" };
    case "queued": return { cls: "badge-neutral", label: "排队中" };
    default: return { cls: "badge-neutral", label: status || "-" };
  }
}

export function modeBadgeMeta(mode) {
  switch (mode) {
    case "read": return { cls: "badge-info", label: "只读" };
    case "write": return { cls: "badge-warn", label: "写入" };
    case "danger": return { cls: "badge-danger", label: "危险" };
    case "unverified": return { cls: "badge-neutral", label: "待标注" };
    default: return { cls: "badge-neutral", label: mode || "-" };
  }
}

// Whitelist ANSI SGR parser producing safe span elements (text nodes only).
const ANSI_RE = /\x1b\[([0-9;]*)m/g;
const ALLOWED_ANSI_CODES = new Set(["1", "30", "31", "32", "33", "34", "35", "36", "37"]);

export function renderAnsiText(text) {
  const pre = el("pre", { class: "pre-box" });
  const str = String(text ?? "");
  let lastIdx = 0;
  let activeClasses = new Set();
  let match;
  ANSI_RE.lastIndex = 0;
  while ((match = ANSI_RE.exec(str)) !== null) {
    if (match.index > lastIdx) {
      const slice = str.slice(lastIdx, match.index);
      if (activeClasses.size > 0) {
        pre.appendChild(el("span", { class: Array.from(activeClasses).join(" "), text: slice }));
      } else {
        pre.appendChild(document.createTextNode(slice));
      }
    }
    const codes = match[1] ? match[1].split(";") : ["0"];
    for (const c of codes) {
      if (c === "0" || c === "") {
        activeClasses.clear();
      } else if (c === "1") {
        activeClasses.add("ansi-bold");
      } else if (ALLOWED_ANSI_CODES.has(c)) {
        for (const existing of Array.from(activeClasses)) {
          if (existing !== "ansi-bold") activeClasses.delete(existing);
        }
        activeClasses.add(`ansi-${c}`);
      }
    }
    lastIdx = ANSI_RE.lastIndex;
  }
  if (lastIdx < str.length) {
    const rest = str.slice(lastIdx);
    if (activeClasses.size > 0) {
      pre.appendChild(el("span", { class: Array.from(activeClasses).join(" "), text: rest }));
    } else {
      pre.appendChild(document.createTextNode(rest));
    }
  }
  return pre;
}

function formatCellValue(v) {
  if (v === null || v === undefined) return "-";
  if (typeof v === "boolean") return v ? "是" : "否";
  if (typeof v === "number") {
    if (Number.isFinite(v) && Number.isInteger(v) && Math.abs(v) >= 10000) return v.toLocaleString("en-US");
    return String(v);
  }
  if (typeof v === "object") {
    try {
      const s = JSON.stringify(v);
      return s.length > 120 ? `${s.slice(0, 120)}…` : s;
    } catch {
      return "[对象]";
    }
  }
  return String(v);
}

export function renderInteractiveTable(rows) {
  if (!Array.isArray(rows) || rows.length === 0) {
    return el("div", { class: "callout", text: "暂无列表记录" });
  }
  const colSet = new Set();
  for (const r of rows.slice(0, 100)) {
    if (r && typeof r === "object" && !Array.isArray(r)) {
      Object.keys(r).forEach((k) => colSet.add(k));
    }
  }
  const cols = colSet.size > 0 ? Array.from(colSet) : ["value"];
  const normalized = colSet.size > 0 ? rows : rows.map((x) => ({ value: x }));

  let filterText = "";
  let sortCol = null;
  let sortAsc = true;
  let page = 0;
  const pageSize = 25;

  const wrapper = el("div", { class: "stack-sm" });
  const searchInput = el("input", {
    class: "input",
    type: "search",
    placeholder: "筛选表格内容…",
    style: "max-width:280px",
  });
  const countSpan = el("span", { class: "small muted" });
  const toolbar = el("div", { class: "row-between" }, [searchInput, countSpan]);
  const tableWrap = el("div", { class: "table-wrap" });
  const pager = el("div", { class: "row-between small muted" });

  function draw() {
    clear(tableWrap);
    clear(pager);
    const q = filterText.trim().toLowerCase();
    let filtered = normalized.filter((r) => {
      if (!q) return true;
      return cols.some((c) => String(r?.[c] ?? "").toLowerCase().includes(q));
    });
    if (sortCol !== null) {
      filtered = [...filtered].sort((a, b) => {
        const av = a?.[sortCol];
        const bv = b?.[sortCol];
        if (typeof av === "number" && typeof bv === "number") return sortAsc ? av - bv : bv - av;
        return sortAsc
          ? String(av ?? "").localeCompare(String(bv ?? ""), "zh-CN")
          : String(bv ?? "").localeCompare(String(av ?? ""), "zh-CN");
      });
    }
    const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
    if (page >= totalPages) page = totalPages - 1;
    const slice = filtered.slice(page * pageSize, (page + 1) * pageSize);
    countSpan.textContent = `共 ${filtered.length} 条`;

    const theadRow = el("tr");
    for (const c of cols) {
      const marker = sortCol === c ? (sortAsc ? " ▲" : " ▼") : "";
      theadRow.appendChild(
        el("th", {
          text: c + marker,
          onclick: () => {
            if (sortCol === c) sortAsc = !sortAsc;
            else { sortCol = c; sortAsc = true; }
            draw();
          },
        })
      );
    }
    const tbody = el("tbody");
    for (const r of slice) {
      const tr = el("tr");
      for (const c of cols) {
        tr.appendChild(el("td", { text: formatCellValue(r?.[c]) }));
      }
      tbody.appendChild(tr);
    }
    tableWrap.appendChild(el("table", { class: "data-table" }, [el("thead", {}, theadRow), tbody]));

    if (totalPages > 1) {
      pager.appendChild(el("span", { text: `第 ${page + 1} / ${totalPages} 页` }));
      pager.appendChild(
        el("div", { class: "row" }, [
          el("button", { class: "btn btn-sm", text: "上一页", disabled: page <= 0, onclick: () => { page -= 1; draw(); } }),
          el("button", { class: "btn btn-sm", text: "下一页", disabled: page >= totalPages - 1, onclick: () => { page += 1; draw(); } }),
        ])
      );
    }
  }

  searchInput.addEventListener("input", () => {
    filterText = searchInput.value;
    page = 0;
    draw();
  });
  draw();
  wrapper.appendChild(toolbar);
  wrapper.appendChild(tableWrap);
  wrapper.appendChild(pager);
  return wrapper;
}

export function renderObjectCards(obj) {
  const stack = el("div", { class: "stack-sm" });
  const entries = Object.entries(obj || {});
  if (entries.length === 0) return el("div", { class: "callout", text: "空对象 {}" });

  const scalars = entries.filter(([, v]) => v === null || typeof v !== "object");
  const nested = entries.filter(([, v]) => v !== null && typeof v === "object");

  if (scalars.length > 0) {
    const kv = el("div", { class: "kv-grid" });
    for (const [k, v] of scalars) {
      kv.appendChild(el("div", { class: "kv-key mono", text: k }));
      kv.appendChild(el("div", { class: "kv-val", text: formatCellValue(v) }));
    }
    stack.appendChild(kv);
  }

  for (const [k, v] of nested) {
    const countLabel = Array.isArray(v) ? `${v.length} 项` : `${Object.keys(v).length} 字段`;
    const body = el("div", { class: "collapsible-body" }, [
      Array.isArray(v) ? renderInteractiveTable(v) : renderObjectCards(v),
    ]);
    const det = el("details", { class: "collapsible", open: Array.isArray(v) && v.length <= 20 }, [
      el("summary", {}, [
        el("span", { class: "mono", text: k }),
        el("span", { class: "badge badge-neutral", style: "margin-left:8px", text: countLabel }),
      ]),
      body,
    ]);
    stack.appendChild(det);
  }
  return stack;
}

export function renderArtifacts(artifacts, { onPreviewHtml }) {
  if (!Array.isArray(artifacts) || artifacts.length === 0) return null;
  const grid = el("div", { class: "artifact-grid" });
  for (const art of artifacts) {
    const dlUrl = `${art.url}?download=1`;
    const actions = el("div", { class: "row" });
    if (art.kind === "html") {
      actions.appendChild(
        el("button", {
          class: "btn btn-sm btn-primary",
          onclick: () => onPreviewHtml?.(art),
        }, [icon("external", 14), "沙箱预览"])
      );
      actions.appendChild(
        el("a", {
          class: "btn btn-sm",
          href: art.url,
          target: "_blank",
          rel: "noopener noreferrer",
        }, "新标签打开")
      );
    }
    actions.appendChild(
      el("a", { class: "btn btn-sm", href: dlUrl }, [icon("download", 14), "下载"])
    );
    grid.appendChild(
      el("div", { class: "artifact-card" }, [
        el("div", { class: "row-between" }, [
          el("div", { class: "row" }, [icon("file", 16), el("strong", { text: art.label || art.name })]),
          el("span", { class: "badge badge-accent", text: (art.kind || "file").toUpperCase() }),
        ]),
        el("div", { class: "small muted mono", text: `${art.name} · ${formatBytes(art.size)}` }),
        actions,
      ])
    );
  }
  return grid;
}

export function renderPendingExecution({ tool, commandDef, params }) {
  const phase = commandDef.confirm && commandDef.previewable ? "preview" : "commit";
  const preview = buildCommandPreview({ tool, commandDef, params, phase });
  return el("div", { class: "card result-panel pending-panel" }, [
    el("div", { class: "row" }, [
      el("span", { class: "spinner", "aria-hidden": "true" }),
      el("strong", { text: `正在执行：${commandDef.label}` }),
      el("span", { class: "small muted", text: "命令已提交，等待结果…" }),
    ]),
    renderCommandLineBlock(preview, {
      label: phase === "preview" ? "预计执行命令（预演）" : "预计执行命令",
      note: "最终以结果中的实际执行命令为准",
    }),
  ]);
}

export function renderCommandLineBlock(cmdLine, { label = "实际执行命令", note = "" } = {}) {
  if (!cmdLine) return null;
  const copyBtn = el("button", {
    class: "btn btn-sm",
    text: "复制命令",
    title: "复制实际执行的命令行",
    onclick: async () => {
      try {
        await navigator.clipboard.writeText(cmdLine);
        copyBtn.textContent = "已复制";
        setTimeout(() => { copyBtn.textContent = "复制命令"; }, 1500);
      } catch {
        copyBtn.textContent = "复制失败";
      }
    },
  });
  return el("div", { class: "cmd-preview stack-sm" }, [
    el("div", { class: "row-between" }, [
      el("div", { class: "row" }, [
        el("strong", { class: "small", text: label }),
        note ? el("span", { class: "small muted", text: note }) : null,
      ]),
      copyBtn,
    ]),
    el("pre", { class: "pre-box cmd-line", text: cmdLine }),
  ]);
}

export function renderExecutionResult(result, { commandDef = null, toolId = null, onPreviewHtml, onRunViewCommand, onNavigateViewCommand, theme = "light" } = {}) {
  const card = el("div", { class: "card result-panel" });
  const sm = statusBadgeMeta(result.status, result.status_badge);

  let activeTab = (commandDef?.view && result.kind === "json") ? "view" : (result.kind === "json" ? "visual" : "text");
  const header = el("div", { class: "result-header" });
  const left = el("div", { class: "row" }, [
    el("span", { class: `badge ${sm.cls}`, text: sm.label }),
    el("span", { class: "small muted mono", text: `退出码 ${result.exit_code ?? "-"}` }),
    el("span", { class: "small muted", text: `耗时 ${result.duration_ms ?? 0} ms` }),
    el("span", { class: "small muted", text: `获取于 ${result.finished_at || "-"}` }),
  ]);
  const tabs = el("div", { class: "tabs" });
  const content = el("div", { class: "stack-sm" });

  const cmdLine = result.command_line || formatArgv(result.argv || []);
  const hideCmdLine = Boolean(commandDef?.hide_form && activeTab === "view");
  const cmdBlock = hideCmdLine ? null : renderCommandLineBlock(cmdLine, {
    label: result.phase === "preview" ? "实际执行命令（预演）" : "实际执行命令",
    note: result.task_id ? `任务 ${result.task_id}` : "",
  });
  card.appendChild(header);
  if (cmdBlock) card.appendChild(cmdBlock);
  card.appendChild(content);

  function drawContent() {
    clear(tabs);
    clear(content);

    const availableTabs = [];
    if (commandDef?.view && result.kind === "json") availableTabs.push(["view", "自定义视图"]);
    if (result.kind === "json") availableTabs.push(["visual", "可视化"]);
    if (result.kind === "json") availableTabs.push(["raw", "原始 JSON"]);
    if (result.kind !== "json") availableTabs.push(["text", "文本输出"]);

    for (const [id, lbl] of availableTabs) {
      tabs.appendChild(
        el("button", {
          class: `tab-btn${activeTab === id ? " active" : ""}`,
          text: lbl,
          onclick: () => { activeTab = id; drawContent(); },
        })
      );
    }

    if (result.truncated) {
      const truncRow = el("div", { class: "callout callout-warn row-between" }, [
        el("span", { text: "输出体积较大，展示内容已截断。" }),
        result.raw_artifact_id
          ? el("a", { class: "btn btn-sm", href: `/api/artifacts/${result.raw_artifact_id}?download=1` }, "下载完整原始输出")
          : null,
      ]);
      content.appendChild(truncRow);
    }

    const artGrid = renderArtifacts(result.artifacts, { onPreviewHtml });
    if (artGrid) content.appendChild(artGrid);

    if (result.stderr && result.stderr.trim()) {
      content.appendChild(
        el("div", { class: `callout ${result.status === "failed" ? "callout-danger" : "callout-warn"} stack-sm` }, [
          el("strong", { text: result.status === "failed" ? "错误输出 (stderr)" : "提示信息 (stderr)" }),
          renderAnsiText(result.stderr),
        ])
      );
    }

    if (activeTab === "view" && commandDef?.view && toolId && result.kind === "json") {
      const iframe = el("iframe", {
        class: "sandbox-frame",
        sandbox: "allow-scripts",
        src: `/api/tools/${encodeURIComponent(toolId)}/view/${encodeURIComponent(commandDef.view)}`,
        title: `${commandDef.label} 自定义视图`,
      });
      iframe.addEventListener("load", () => {
        iframe.contentWindow?.postMessage(
          { type: "render", theme, data: result.data, result, command: commandDef.id, view: commandDef.view },
          "*"
        );
      });
      const msgHandler = (evt) => {
        if (!iframe.isConnected) {
          window.removeEventListener("message", msgHandler);
          return;
        }
        if (evt.source !== iframe.contentWindow) return;
        const msg = evt.data;
        if (msg && msg.type === "resize" && Number.isFinite(msg.height)) {
          iframe.style.height = `${Math.max(320, Math.min(8000, msg.height))}px`;
          return;
        }
        if (msg && msg.type === "run" && typeof msg.command === "string") {
          onRunViewCommand?.(msg.command, msg.params || {});
          return;
        }
        if (msg && msg.type === "navigate" && typeof msg.command === "string") {
          onNavigateViewCommand?.(msg.command, msg.params || {});
        }
      };
      window.addEventListener("message", msgHandler);
      content.appendChild(iframe);
      return;
    }

    if (activeTab === "raw") {
      content.appendChild(el("pre", { class: "pre-box", text: JSON.stringify(result.data, null, 2) }));
      return;
    }

    if (activeTab === "text") {
      const txt = typeof result.data === "string" ? result.data : (result.stdout_excerpt || "(无输出)");
      content.appendChild(renderAnsiText(txt));
      return;
    }

    // Visual JSON rendering
    const data = result.data;
    const display = commandDef?.display || {};
    if (Array.isArray(data)) {
      content.appendChild(renderInteractiveTable(data));
      return;
    }
    if (data && typeof data === "object") {
      if (display.rows_path) {
        const rows = getByDotPath(data, display.rows_path);
        const summaryCopy = { ...data };
        if (Object.keys(summaryCopy).length > 1) {
          const rest = Object.fromEntries(
            Object.entries(summaryCopy).filter(([k]) => k !== display.rows_path.split(".")[0])
          );
          if (Object.keys(rest).length > 0) {
            content.appendChild(renderObjectCards(rest));
          }
        }
        if (Array.isArray(rows)) {
          content.appendChild(renderInteractiveTable(rows));
          return;
        }
      }
      if (display.layout === "raw") {
        content.appendChild(el("pre", { class: "pre-box", text: JSON.stringify(data, null, 2) }));
        return;
      }
      content.appendChild(renderObjectCards(data));
      return;
    }
    content.appendChild(el("pre", { class: "pre-box", text: String(data ?? result.stdout_excerpt ?? "") }));
  }

  header.appendChild(left);
  header.appendChild(tabs);
  drawContent();
  return card;
}
