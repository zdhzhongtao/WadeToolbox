// Main SPA controller for WadeCliHub (hash routing, search, favorites, tasks, watch banners).

import { apiGet, apiPost, apiPut, bootstrapSession, startPresence } from "./api.js";
import { buildCommandPreview } from "./command_preview.js";
import { renderAuditView } from "./components/audit.js";
import { renderDevShowcase } from "./components/dev_showcase.js";
import { buildCommandForm } from "./components/form.js";
import { closeModal, commandConfirmModal, openModal, previewHtmlArtifactModal } from "./components/modal.js";
import { renderConfigView, renderSettingsView, renderToolsAdminView } from "./components/tools_admin.js";
import { renderWorkflowWizard } from "./components/workflow.js";
import { icon } from "./icons.js";
import { clear, el, modeBadgeMeta, renderArtifacts, renderExecutionResult, renderPendingExecution, statusBadgeMeta } from "./render.js";

const state = {
  tools: [],
  overlay: { tools: {}, custom_tools: [], settings: { theme: "system" } },
  recentAudit: [],
  activeTasks: new Map(),
  lastResults: new Map(), // `${tool}:${cmd}` -> ExecutionResult
  pendingPrefill: null,   // { tool, command, params }
  returnHash: null,       // return target for menu:false sub-page forms
  activity: [],           // 最近执行活动（实时可视化：点了什么、跑了什么、结果如何）
  sseStatus: "connecting",
  changedTools: new Set(),
  theme: localStorage.getItem("wadehub_theme") || "system",
  serverStopped: false,
};

function pushActivity(entry) {
  const rec = {
    id: `a_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`,
    ts: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
    ...entry,
  };
  state.activity.unshift(rec);
  if (state.activity.length > 60) state.activity.length = 60;
  window.dispatchEvent(new CustomEvent("wadehub:activity"));
  return rec.id;
}

function updateActivity(id, patch) {
  const rec = state.activity.find((x) => x.id === id);
  if (!rec) return;
  for (const [k, v] of Object.entries(patch || {})) {
    if (v !== undefined) rec[k] = v;
  }
  window.dispatchEvent(new CustomEvent("wadehub:activity"));
}

const sidebarEl = () => document.getElementById("sidebar");
const topbarEl = () => document.getElementById("topbar");
const workspaceEl = () => document.getElementById("workspace");
const offlineBannerEl = () => document.getElementById("offline-banner");
const watchBannerEl = () => document.getElementById("watch-banner");
const taskTrayEl = () => document.getElementById("task-tray");
const toastRootEl = () => document.getElementById("toast-root");

function applyTheme(theme) {
  state.theme = theme || "system";
  localStorage.setItem("wadehub_theme", state.theme);
  if (state.theme === "system") {
    document.documentElement.removeAttribute("data-theme");
  } else {
    document.documentElement.setAttribute("data-theme", state.theme);
  }
  // Keep sandboxed custom views (dashboard etc.) in sync with the active theme
  document.querySelectorAll("iframe.sandbox-frame").forEach((frame) => {
    try {
      frame.contentWindow?.postMessage({ type: "theme", theme: effectiveTheme() }, "*");
    } catch { /* ignore */ }
  });
}

function effectiveTheme() {
  if (state.theme === "light" || state.theme === "dark") return state.theme;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function toast(message, kind = "ok") {
  const node = el("div", { class: `toast toast-${kind}`, text: message });
  toastRootEl().appendChild(node);
  setTimeout(() => node.remove(), 3500);
}

function parseRoute() {
  const raw = (window.location.hash || "#/").replace(/^#\/?/, "");
  const parts = raw.split("/").filter(Boolean);
  if (parts.length === 0) return { view: "home" };
  if (parts[0] === "audit") return { view: "audit" };
  if (parts[0] === "tools") return { view: "tools" };
  if (parts[0] === "settings") return { view: "settings" };
  if (parts[0] === "__dev" && parts[1] === "components") return { view: "dev" };
  const toolId = parts[0];
  if (parts[1] === "workflow" && parts[2]) return { view: "workflow", toolId, workflowId: parts[2] };
  if (parts[1] === "config") return { view: "config", toolId };
  return { view: "tool", toolId, commandId: parts[1] || null };
}

function navigate(hash) {
  if (window.location.hash === hash) renderRoute();
  else window.location.hash = hash;
}

function isFavorite(toolId, cmdId) {
  const favs = state.overlay?.tools?.[toolId]?.favorites || [];
  return favs.includes(cmdId);
}

async function toggleFavorite(toolId, cmdId) {
  const curOv = state.overlay?.tools?.[toolId] || {};
  const favs = new Set(curOv.favorites || []);
  if (favs.has(cmdId)) favs.delete(cmdId);
  else favs.add(cmdId);
  await apiPut("/api/overlay", { tools: { [toolId]: { ...curOv, favorites: Array.from(favs) } } });
  await refreshMetadata();
  renderChrome();
}

async function refreshMetadata() {
  const [toolsRes, overlayRes, auditRes] = await Promise.all([
    apiGet("/api/tools"),
    apiGet("/api/overlay"),
    apiGet("/api/audit?limit=12"),
  ]);
  state.tools = toolsRes.tools || [];
  state.overlay = overlayRes || state.overlay;
  state.recentAudit = auditRes.items || [];
}

function renderTaskTray() {
  const tray = clear(taskTrayEl());
  for (const task of state.activeTasks.values()) {
    if (!["queued", "running"].includes(task.status)) continue;
    const pct = task.progress?.percent;
    const label = task.status === "queued"
      ? `排队中（第 ${task.queue_position ?? "?"} 位）`
      : (pct !== null && pct !== undefined ? `运行中 ${pct}%` : `运行中 · ${Math.round((task.elapsed_ms || 0) / 1000)}s`);
    const fill = el("div", { class: "progress-fill", style: `width:${pct ?? 35}%` });
    tray.appendChild(
      el("div", { class: "task-chip stack-sm" }, [
        el("div", { class: "row-between" }, [
          el("strong", { class: "small", text: `${task.tool} / ${task.command}` }),
          task.cancelable
            ? el("button", {
                class: "btn btn-sm btn-danger",
                text: "取消",
                onclick: async () => {
                  try {
                    await apiPost(`/api/tasks/${encodeURIComponent(task.task_id)}/cancel`);
                    toast("已发送取消请求", "warn");
                  } catch (err) {
                    toast(`取消失败：${err.message}`, "danger");
                  }
                },
              })
            : el("span", { class: "badge badge-neutral", text: "不可取消" }),
        ]),
        el("div", { class: "small muted", text: label }),
        task.command_line ? el("div", { class: "small muted mono task-cmd", title: task.command_line, text: task.command_line }) : null,
        el("div", { class: "progress-track" }, fill),
      ])
    );
  }
}

async function pollTaskUntilDone(taskId, tool, cmdDef, actId = null) {
  while (true) {
    await new Promise((r) => setTimeout(r, document.hidden ? 2500 : 1000));
    if (state.serverStopped) return null;
    try {
      const snap = await apiGet(`/api/tasks/${encodeURIComponent(taskId)}`);
      state.activeTasks.set(taskId, snap);
      renderTaskTray();
      if (!["queued", "running"].includes(snap.status)) {
        state.activeTasks.delete(taskId);
        renderTaskTray();
        if (snap.result) {
          if (actId) {
            updateActivity(actId, {
              status: snap.result.status,
              commandLine: snap.result.command_line || snap.command_line,
              exitCode: snap.result.exit_code,
              durationMs: snap.result.duration_ms,
            });
          }
          return snap.result;
        }
        if (actId) updateActivity(actId, { status: snap.status === "done" ? "ok" : "failed", message: snap.status });
        return null;
      }
    } catch {
      if (actId) updateActivity(actId, { status: "failed", message: "任务轮询失败" });
      return null;
    }
  }
}

async function runRequest(tool, cmdDef, { params, phase, confirm = false, escalate = [] }) {
  const previewLine = buildCommandPreview({ tool, commandDef: cmdDef, params, phase, escalate });
  const actId = pushActivity({
    tool: tool.id,
    command: cmdDef.id,
    label: cmdDef.label,
    phase,
    status: "running",
    commandLine: previewLine,
  });
  let res;
  try {
    res = await apiPost("/api/run", {
      tool: tool.id,
      command: cmdDef.id,
      params,
      phase,
      confirm,
      escalate,
    });
  } catch (err) {
    updateActivity(actId, { status: "failed", message: err.message });
    throw err;
  }
  if (res.task_id && !res.finished_at) {
    updateActivity(actId, { status: "running", taskId: res.task_id, commandLine: res.command_line || previewLine });
    state.activeTasks.set(res.task_id, {
      ...res,
      tool: tool.id,
      command: cmdDef.id,
      phase,
      cancelable: Boolean(cmdDef.cancelable),
    });
    renderTaskTray();
    toast(`后台任务已启动：${tool.name} / ${cmdDef.label}`, "ok");
    return await pollTaskUntilDone(res.task_id, tool, cmdDef, actId);
  }
  updateActivity(actId, {
    status: res.status,
    commandLine: res.command_line || previewLine,
    exitCode: res.exit_code,
    durationMs: res.duration_ms,
    taskId: res.task_id,
  });
  return res;
}

async function executeCommand(tool, cmdDef, params) {
  try {
    if (tool.disabled) {
      toast("该工具已禁用，请先在工具管理中启用", "warn");
      return null;
    }
    let result = null;
    if (cmdDef.confirm) {
      let previewRes = null;
      let initialEsc = [];
      if (cmdDef.previewable) {
        previewRes = await runRequest(tool, cmdDef, { params, phase: "preview" });
        if (!previewRes) return null;
        initialEsc = previewRes.available_escalations || [];
      }
      const decision = await commandConfirmModal({
        toolName: tool.name,
        tool,
        commandDef: cmdDef,
        params,
        previewResult: previewRes,
        escalations: initialEsc,
        confirmLabel: cmdDef.mode === "danger" ? "确认执行" : "确认提交",
      });
      if (!decision.confirmed) {
        return previewRes;
      }
      result = await runRequest(tool, cmdDef, {
        params,
        phase: "commit",
        confirm: true,
        escalate: decision.escalate,
      });
      // Fallback escalation retry when concurrent change or error_match triggers after commit
      if (result && result.status === "failed" && (result.available_escalations || []).length > 0) {
        const retryDecision = await commandConfirmModal({
          toolName: tool.name,
          tool,
          commandDef: cmdDef,
          params,
          previewResult: result,
          escalations: result.available_escalations,
          confirmLabel: "确认升级并重试",
          isRetryAfterFailure: true,
        });
        if (retryDecision.confirmed && retryDecision.escalate.length > 0) {
          result = await runRequest(tool, cmdDef, {
            params,
            phase: "commit",
            confirm: true,
            escalate: retryDecision.escalate,
          });
        }
      }
    } else {
      result = await runRequest(tool, cmdDef, { params, phase: "commit" });
    }

    if (result) {
      state.lastResults.set(`${tool.id}:${cmdDef.id}`, result);
      await refreshMetadata().catch(() => {});
      if (result.status === "ok") toast(`${cmdDef.label} 执行完成`, "ok");
      else if (result.status === "warning") toast(`${cmdDef.label} 完成（含警告）`, "warn");
      else if (result.status === "canceled") toast(`${cmdDef.label} 已取消`, "warn");
      else toast(`${cmdDef.label} 执行未通过 (${result.status})`, "danger");
    }
    return result;
  } catch (err) {
    toast(`执行失败：${err.message}`, "danger");
    return null;
  }
}

function openSearchModal() {
  const input = el("input", {
    class: "input",
    type: "search",
    placeholder: "搜索工具名、命令名、中文标签或参数名…",
  });
  const list = el("div", { class: "search-list" });
  const entries = [];
  for (const t of state.tools) {
    if (t.hidden) continue;
    entries.push({
      kind: "tool",
      title: t.name,
      sub: t.description,
      hash: `#/${t.id}`,
      badge: "工具",
      search: `${t.id} ${t.name} ${t.description}`.toLowerCase(),
    });
    for (const c of t.commands || []) {
      const pNames = (c.params || []).map((p) => `${p.name} ${p.label}`).join(" ");
      entries.push({
        kind: "cmd",
        title: `${t.name} · ${c.label}`,
        sub: c.argv.join(" "),
        hash: `#/${t.id}/${c.id}`,
        badge: modeBadgeMeta(c.mode).label,
        search: `${t.id} ${t.name} ${c.id} ${c.label} ${c.argv.join(" ")} ${pNames}`.toLowerCase(),
      });
    }
  }

  function drawHits() {
    clear(list);
    const q = input.value.trim().toLowerCase();
    const hits = entries.filter((e) => !q || e.search.includes(q)).slice(0, 30);
    if (hits.length === 0) {
      list.appendChild(el("div", { class: "callout", text: "未找到匹配的工具或命令。" }));
      return;
    }
    for (const h of hits) {
      list.appendChild(
        el("button", {
          class: "search-hit",
          onclick: () => { closeModal(); navigate(h.hash); },
        }, [
          el("div", {}, [
            el("div", { text: h.title }),
            el("div", { class: "small muted mono", text: h.sub }),
          ]),
          el("span", { class: "badge badge-neutral", text: h.badge }),
        ])
      );
    }
  }

  input.addEventListener("input", drawHits);
  drawHits();
  openModal(
    el("div", { class: "modal-card stack-sm" }, [
      el("div", { class: "row-between" }, [
        el("strong", { text: "全局搜索" }),
        el("button", { class: "btn btn-sm", text: "关闭", onclick: closeModal }),
      ]),
      input,
      list,
    ])
  );
  input.focus();
}

function renderBanners() {
  const ob = offlineBannerEl();
  if (state.serverStopped) {
    ob.textContent = "本地服务已停止，请重新运行 wadehub.cmd。";
    ob.classList.remove("hidden");
  } else {
    ob.classList.add("hidden");
  }

  const wb = watchBannerEl();
  clear(wb);
  const route = parseRoute();
  if (route.toolId && state.changedTools.has(route.toolId)) {
    wb.appendChild(el("span", { text: "检测到本地配置或状态文件已变更（可能来自 Agent 或外部编辑）。" }));
    wb.appendChild(
      el("button", {
        class: "btn btn-sm btn-primary",
        text: "刷新数据",
        onclick: async () => {
          state.changedTools.delete(route.toolId);
          await refreshMetadata();
          renderBanners();
          renderRoute();
        },
      })
    );
    wb.classList.remove("hidden");
  } else {
    wb.classList.add("hidden");
  }
}

function renderChrome() {
  const route = parseRoute();
  const sb = clear(sidebarEl());
  const backdrop = document.getElementById("sidebar-backdrop");
  const closeDrawer = () => {
    sb.classList.remove("open");
    backdrop.classList.add("hidden");
  };
  backdrop.onclick = closeDrawer;

  sb.appendChild(
    el("div", { class: "sidebar-brand" }, [
      el("div", { class: "brand-mark" }, icon("terminal", 18)),
      el("div", {}, [
        el("div", { class: "brand-title", text: "WadeCliHub" }),
        el("div", { class: "brand-sub", text: "CLI 留给 Agent · Web 给人点" }),
      ]),
    ])
  );

  const navMain = el("div", { class: "nav-section stack-sm" }, [
    el("div", { class: "nav-section-label", text: "工作台" }),
    el("a", { class: `nav-item${route.view === "home" ? " active" : ""}`, href: "#/", onclick: closeDrawer }, [icon("home", 16), "工具总览"]),
  ]);
  sb.appendChild(navMain);

  const visibleTools = state.tools.filter((t) => !t.hidden);
  const navTools = el("div", { class: "nav-section stack-sm" }, [
    el("div", { class: "nav-section-label", text: "CLI 工具" }),
  ]);
  for (const t of visibleTools) {
    const dotCls = t.disabled ? "dot-disabled" : (t.health?.status === "ok" ? "dot-ok" : "dot-error");
    navTools.appendChild(
      el("a", {
        class: `nav-item${route.toolId === t.id ? " active" : ""}`,
        href: `#/${t.id}`,
        onclick: closeDrawer,
      }, [
        el("div", { class: "nav-tool-badge", style: `background:${t.color || "#6366f1"}` }, icon(t.icon || "terminal", 14)),
        el("span", { text: t.name }),
        el("span", { class: `nav-tool-dot ${dotCls}`, title: t.disabled ? "已禁用" : (t.health?.status === "ok" ? "健康" : "异常") }),
      ])
    );
  }
  sb.appendChild(navTools);

  sb.appendChild(
    el("div", { class: "nav-section stack-sm", style: "margin-top:auto" }, [
      el("div", { class: "nav-section-label", text: "框架" }),
      el("a", { class: `nav-item${route.view === "audit" ? " active" : ""}`, href: "#/audit", onclick: closeDrawer }, [icon("history", 16), "审计与日志"]),
      el("a", { class: `nav-item${route.view === "tools" ? " active" : ""}`, href: "#/tools", onclick: closeDrawer }, [icon("layers", 16), "工具管理"]),
      el("a", { class: `nav-item${route.view === "settings" ? " active" : ""}`, href: "#/settings", onclick: closeDrawer }, [icon("settings", 16), "系统设置"]),
      el("a", { class: `nav-item${route.view === "dev" ? " active" : ""}`, href: "#/__dev/components", onclick: closeDrawer }, [icon("code", 16), "组件预览"]),
    ])
  );

  // Topbar
  const tb = clear(topbarEl());
  tb.appendChild(
    el("button", {
      class: "btn btn-icon btn-ghost mobile-menu-btn",
      "aria-label": "打开菜单",
      onclick: () => {
        sb.classList.toggle("open");
        backdrop.classList.toggle("hidden", !sb.classList.contains("open"));
      },
    }, icon("menu", 18))
  );
  tb.appendChild(
    el("button", { class: "search-trigger", onclick: openSearchModal }, [
      icon("search", 15),
      el("span", { text: "搜索工具、命令、参数…" }),
      el("span", { class: "search-kbd", text: "Ctrl+K" }),
    ])
  );

  const sseLabel = state.sseStatus === "connected" ? "实时已连接" : (state.sseStatus === "disconnected" ? "连接已断开" : "连接中…");
  const nextTheme = effectiveTheme() === "dark" ? "light" : "dark";
  const runningCount = state.activity.filter((a) => a.status === "running").length;
  tb.appendChild(
    el("div", { class: "row", style: "margin-left:auto" }, [
      el("button", {
        class: "btn btn-sm btn-ghost",
        title: "查看最近执行活动（点了什么、跑了什么命令、结果如何）",
        onclick: openActivityModal,
      }, [
        icon("play", 14),
        runningCount > 0 ? `执行活动 · ${runningCount} 运行中` : "执行活动",
        state.activity.length > 0 ? el("span", { class: "badge badge-neutral", text: String(state.activity.length) }) : null,
      ]),
      el("button", {
        class: "btn btn-sm btn-ghost",
        title: "刷新工具与审计摘要",
        onclick: async () => { await refreshMetadata(); renderChrome(); renderRoute(); toast("已刷新", "ok"); },
      }, [icon("refresh", 15), "刷新"]),
      el("button", {
        class: "btn btn-icon btn-ghost",
        title: `切换为${nextTheme === "dark" ? "深色" : "浅色"}主题`,
        onclick: () => { applyTheme(nextTheme); renderChrome(); },
      }, icon(effectiveTheme() === "dark" ? "sun" : "moon", 16)),
      el("div", { class: `sse-pill ${state.sseStatus}` }, [
        el("span", { class: "dot" }),
        el("span", { text: sseLabel }),
      ]),
    ])
  );
}

function openActivityModal() {
  const list = el("div", { class: "activity-list" });
  function draw() {
    clear(list);
    if (state.activity.length === 0) {
      list.appendChild(el("div", { class: "callout", text: "本次会话尚未执行任何命令。点击任意命令的“执行/预演并确认”后会在这里实时出现。" }));
      return;
    }
    for (const rec of state.activity) {
      const sm = rec.status === "running"
        ? { cls: "badge-info", label: "执行中…" }
        : statusBadgeMeta(rec.status, null);
      const meta = [];
      if (rec.phase === "preview") meta.push("预演");
      if (rec.exitCode !== undefined && rec.exitCode !== null) meta.push(`退出码 ${rec.exitCode}`);
      if (rec.durationMs !== undefined && rec.durationMs !== null) meta.push(`${rec.durationMs} ms`);
      if (rec.message) meta.push(rec.message);
      list.appendChild(
        el("div", { class: `activity-item activity-${rec.status || "running"}` }, [
          el("div", { class: "row-between" }, [
            el("div", { class: "row" }, [
              el("span", { class: "badge " + sm.cls, text: sm.label }),
              el("strong", { text: `${rec.tool} / ${rec.label || rec.command}` }),
              rec.status === "running" ? el("span", { class: "spinner", "aria-hidden": "true" }) : null,
            ]),
            el("span", { class: "small muted mono", text: rec.ts || "" }),
          ]),
          el("pre", { class: "pre-box cmd-line", text: rec.commandLine || "(无命令信息)" }),
          meta.length > 0 ? el("div", { class: "small muted", text: meta.join(" · ") }) : null,
        ])
      );
    }
  }
  draw();
  const onActivity = () => draw();
  window.addEventListener("wadehub:activity", onActivity);
  closeModal();
  const root = document.getElementById("modal-root");
  const card = el("div", { class: "modal-card modal-wide stack-sm" }, [
    el("div", { class: "row-between" }, [
      el("strong", { text: "执行活动（实时）" }),
      el("button", { class: "btn btn-sm", text: "关闭", onclick: () => { window.removeEventListener("wadehub:activity", onActivity); closeModal(); } }),
    ]),
    el("div", { class: "small muted", text: "每条记录显示实际执行的命令行（含参数与 --json 等）、运行状态、退出码与耗时。" }),
    list,
  ]);
  openModal(card, { onClose: () => window.removeEventListener("wadehub:activity", onActivity) });
}

function renderHomeView() {
  const root = el("div", { class: "stack" });
  const totalCmds = state.tools.reduce((acc, t) => acc + (t.command_count || 0), 0);
  const healthyCount = state.tools.filter((t) => t.health?.status === "ok" && !t.disabled).length;

  root.appendChild(
    el("div", { class: "page-header" }, [
      el("div", {}, [
        el("h1", { class: "page-title", text: "工具总览" }),
        el("p", { class: "page-subtitle", text: "统一编排 cli/tools 下所有 Python 命令行工具；CLI 原样保留给 Agent 调用。" }),
      ]),
      el("a", { class: "btn btn-primary", href: "#/tools" }, [icon("layers", 15), "管理工具"]),
    ])
  );

  root.appendChild(
    el("div", { class: "grid-kpi" }, [
      el("div", { class: "kpi-card" }, [el("div", { class: "kpi-label", text: "已发现工具" }), el("div", { class: "kpi-value", text: String(state.tools.length) })]),
      el("div", { class: "kpi-card" }, [el("div", { class: "kpi-label", text: "健康可用" }), el("div", { class: "kpi-value", text: String(healthyCount) })]),
      el("div", { class: "kpi-card" }, [el("div", { class: "kpi-label", text: "开放命令数" }), el("div", { class: "kpi-value", text: String(totalCmds) })]),
      el("div", { class: "kpi-card" }, [el("div", { class: "kpi-label", text: "运行中任务" }), el("div", { class: "kpi-value", text: String(state.activeTasks.size) })]),
    ])
  );

  // Favorites pinned bar
  const favItems = [];
  for (const t of state.tools) {
    if (t.hidden) continue;
    for (const cid of state.overlay?.tools?.[t.id]?.favorites || []) {
      const cmd = (t.commands || []).find((c) => c.id === cid);
      if (cmd) favItems.push({ tool: t, cmd });
    }
  }
  if (favItems.length > 0) {
    root.appendChild(
      el("div", { class: "card card-compact stack-sm" }, [
        el("div", { class: "row" }, [icon("star", 15), el("strong", { text: "常用置顶" })]),
        el("div", { class: "row" }, favItems.map(({ tool, cmd }) =>
          el("a", { class: "chip", href: `#/${tool.id}/${cmd.id}`, text: `${tool.name} · ${cmd.label}` })
        )),
      ])
    );
  }

  // Tool grid
  const grid = el("div", { class: "grid-cards" });
  for (const t of state.tools.filter((x) => !x.hidden)) {
    const healthBadge = t.disabled
      ? el("span", { class: "badge badge-neutral", text: "已禁用" })
      : (t.health?.status === "ok"
          ? el("span", { class: "badge badge-ok", text: "健康" })
          : el("span", { class: "badge badge-danger", text: "异常" }));
    grid.appendChild(
      el("div", {
        class: "card tool-card",
        onclick: () => navigate(`#/${t.id}`),
      }, [
        el("div", { class: "row-between" }, [
          el("div", { class: "tool-icon-lg", style: `background:${t.color || "#6366f1"}` }, icon(t.icon || "terminal", 20)),
          healthBadge,
        ]),
        el("div", {}, [
          el("div", { style: "font-weight:700;font-size:15px", text: t.name }),
          el("div", { class: "small muted", style: "margin-top:4px", text: t.description }),
        ]),
        el("div", { class: "row-between small muted" }, [
          el("span", { class: "mono", text: t.entry || t.package }),
          el("span", { text: `${t.command_count} 条命令` }),
        ]),
      ])
    );
  }
  root.appendChild(grid);

  // Recent executions
  if (state.recentAudit.length > 0) {
    const tbody = el("tbody");
    for (const rec of state.recentAudit.slice(0, 8)) {
      const sm = statusBadgeMeta(rec.status, null);
      tbody.appendChild(
        el("tr", {
          style: "cursor:pointer",
          onclick: () => {
            state.pendingPrefill = { tool: rec.tool, command: rec.command, params: rec.params || {} };
            navigate(`#/${rec.tool}/${rec.command}`);
          },
        }, [
          el("td", { class: "mono small", text: rec.ts || "-" }),
          el("td", { text: rec.tool }),
          el("td", { class: "mono", text: rec.command }),
          el("td", {}, el("span", { class: `badge ${sm.cls}`, text: sm.label })),
          el("td", { text: `${rec.duration_ms ?? 0} ms` }),
        ])
      );
    }
    root.appendChild(
      el("div", { class: "card stack-sm" }, [
        el("div", { class: "row-between" }, [
          el("strong", { text: "最近执行（点击回填参数）" }),
          el("a", { class: "btn btn-sm btn-ghost", href: "#/audit", text: "查看全部审计" }),
        ]),
        el("div", { class: "table-wrap" }, el("table", { class: "data-table" }, [
          el("thead", {}, el("tr", {}, ["时间", "工具", "命令", "状态", "耗时"].map((h) => el("th", { text: h })))),
          tbody,
        ])),
      ])
    );
  }
  return root;
}

let workspaceRenderSeq = 0;

async function renderToolWorkspace(toolId, commandId) {
  workspaceRenderSeq += 1;
  const ws = workspaceEl();
  clear(ws);
  let tool;
  try {
    tool = await apiGet(`/api/tools/${encodeURIComponent(toolId)}`);
  } catch (err) {
    ws.appendChild(el("div", { class: "callout callout-danger", text: `加载工具失败：${err.message}` }));
    return;
  }

  const cmdMap = new Map((tool.commands || []).map((c) => [c.id, c]));
  const selectedCmd = (commandId && cmdMap.get(commandId)) || tool.commands?.[0] || null;
  if (!selectedCmd) {
    ws.appendChild(el("div", { class: "callout", text: "该工具暂无开放命令。" }));
    return;
  }

  const header = el("div", { class: "page-header" }, [
    el("div", { class: "row" }, [
      el("div", { class: "tool-icon-lg", style: `background:${tool.color || "#6366f1"}` }, icon(tool.icon || "terminal", 20)),
      el("div", {}, [
        el("h1", { class: "page-title", text: tool.name }),
        el("p", { class: "page-subtitle", text: tool.description }),
      ]),
    ]),
    el("div", { class: "row" }, [
      (tool.config_view || []).length > 0
        ? el("a", { class: "btn btn-sm", href: `#/${tool.id}/config` }, [icon("wrench", 14), "配置摘要"])
        : null,
      ...(tool.workflows || []).map((wf) =>
        el("a", { class: "btn btn-sm btn-primary", href: `#/${tool.id}/workflow/${wf.id}` }, [icon("workflow", 14), wf.label])
      ),
    ]),
  ]);

  const cmdListCard = el("div", { class: "card cmd-list-panel stack-sm" });
  for (const grp of tool.groups || []) {
    cmdListCard.appendChild(el("div", { class: "cmd-group-title", text: grp.label }));
    for (const cid of grp.commands || []) {
      const c = cmdMap.get(cid);
      if (!c) continue;
      const mm = modeBadgeMeta(c.mode);
      cmdListCard.appendChild(
        el("button", {
          class: `cmd-item${c.id === selectedCmd.id ? " active" : ""}`,
          onclick: () => navigate(`#/${tool.id}/${c.id}`),
        }, [
          el("span", { text: c.label }),
          el("span", { class: `badge ${mm.cls}`, style: "font-size:10px;padding:1px 6px", text: mm.label }),
        ])
      );
    }
  }

  const rightCol = el("div", { class: "stack" });
  const resultHost = el("div");
  const mm = modeBadgeMeta(selectedCmd.mode);
  const favStarred = isFavorite(tool.id, selectedCmd.id);

  let initialValues = {};
  if (state.pendingPrefill && state.pendingPrefill.tool === tool.id && state.pendingPrefill.command === selectedCmd.id) {
    initialValues = state.pendingPrefill.params || {};
    state.pendingPrefill = null;
  }
  let lastParams = { ...initialValues };
  const mySeq = ++workspaceRenderSeq;
  const alive = () => mySeq === workspaceRenderSeq;

  const isPageView = Boolean(selectedCmd.hide_form && selectedCmd.view && selectedCmd.mode === "read");
  const isSubPage = selectedCmd.menu === false;
  const backTarget = state.returnHash || `#/${tool.id}`;

  const clearToolResults = () => {
    for (const key of Array.from(state.lastResults.keys())) {
      if (key.startsWith(`${tool.id}:`)) state.lastResults.delete(key);
    }
  };

  const handleViewNavigate = (subCmdId, subParams) => {
    if (!cmdMap.has(subCmdId)) {
      toast(`未找到目标操作：${subCmdId}`, "danger");
      return;
    }
    state.returnHash = window.location.hash || `#/${tool.id}/${selectedCmd.id}`;
    state.pendingPrefill = { tool: tool.id, command: subCmdId, params: subParams || {} };
    navigate(`#/${tool.id}/${subCmdId}`);
  };

  const showGeneratedArtifactsModal = (title, artifacts) => {
    const grid = renderArtifacts(artifacts, { onPreviewHtml: previewHtmlArtifactModal });
    if (!grid) return;
    openModal(
      el("div", { class: "modal-card modal-wide stack-sm" }, [
        el("div", { class: "row-between" }, [
          el("strong", { text: title || "已生成文件" }),
          el("button", { class: "btn btn-sm", text: "关闭", onclick: closeModal }),
        ]),
        grid,
      ])
    );
  };

  let iframeEl = null;
  function drawResult(res, cmdDef) {
    if (!alive()) return;
    clear(resultHost);
    iframeEl = null;
    resultHost.appendChild(
      renderExecutionResult(res, {
        commandDef: cmdDef,
        toolId: tool.id,
        onPreviewHtml: previewHtmlArtifactModal,
        onRunViewCommand: handleViewRun,
        onNavigateViewCommand: handleViewNavigate,
        theme: effectiveTheme(),
      })
    );
    iframeEl = resultHost.querySelector("iframe.sandbox-frame");
  }

  async function handleViewRun(subCmdId, subParams) {
    const subCmd = cmdMap.get(subCmdId);
    if (!subCmd) return null;
    const safeParams = subParams || {};
    if (subCmdId === selectedCmd.id) {
      lastParams = safeParams;
      clear(resultHost);
      resultHost.appendChild(renderPendingExecution({ tool, commandDef: selectedCmd, params: safeParams }));
      try {
        const fresh = await runRequest(tool, selectedCmd, { params: safeParams, phase: "commit" });
        if (fresh && fresh.status && alive()) {
          state.lastResults.set(`${tool.id}:${selectedCmd.id}`, fresh);
          drawResult(fresh, selectedCmd);
          return fresh;
        }
      } catch (err) {
        toast(`执行失败：${err.message}`, "danger");
      }
      if (alive()) clear(resultHost);
      return null;
    }
    clear(resultHost);
    resultHost.appendChild(renderPendingExecution({ tool, commandDef: subCmd, params: safeParams }));
    const subRes = await executeCommand(tool, subCmd, safeParams);
    if (!alive()) return subRes;
    if (!subRes) {
      clear(resultHost);
      return null;
    }
    // 取消确认（仅返回预演结果）时恢复视图数据，不打断当前面板
    if (subRes.status_badge === "preview") {
      const prevView = state.lastResults.get(`${tool.id}:${selectedCmd.id}`);
      if (prevView) drawResult(prevView, selectedCmd);
      else clear(resultHost);
      return subRes;
    }
    const okLike = subRes.status === "ok" || subRes.status === "warning";
    if (okLike && (subCmd.mode === "write" || subCmd.mode === "danger")) {
      clearToolResults();
    }
    if (okLike && selectedCmd.mode === "read" && selectedCmd.view) {
      if (Array.isArray(subRes.artifacts) && subRes.artifacts.length > 0) {
        const prevView = state.lastResults.get(`${tool.id}:${selectedCmd.id}`);
        if (prevView) drawResult(prevView, selectedCmd);
        else clear(resultHost);
        showGeneratedArtifactsModal(`${subCmd.label} — 已生成文件`, subRes.artifacts);
        return subRes;
      }
      // 视图内触发动作成功后，重新执行当前只读视图命令以刷新数据（保留仪表盘/面板视图）；
      // 刷新期间保留原视图（略降不透明度）而不是替换成子命令的 JSON 结果，避免界面闪跳。
      try {
        iframeEl?.classList.add("is-refreshing");
        const fresh = await runRequest(tool, selectedCmd, { params: lastParams, phase: "commit" });
        if (fresh && fresh.status && alive()) {
          state.lastResults.set(`${tool.id}:${selectedCmd.id}`, fresh);
          const msg = subRes?.data?.message || fresh?.data?.message || "";
          if (msg) toast(msg, okLike ? "ok" : "warn");
          drawResult(fresh, selectedCmd);
          return subRes;
        }
      } catch { /* 回退为展示子命令结果 */ }
      if (alive()) iframeEl?.classList.remove("is-refreshing");
    }
    drawResult(subRes, subCmd);
    return subRes;
  }

  const livePreviewEl = el("div", { class: "live-cmd-preview" });

  const drawFormCard = () => {
    const { form, collectParams } = buildCommandForm({
      tool,
      commandDef: selectedCmd,
      initialValues,
      onSubmit: async (params) => {
        lastParams = params;
        clear(resultHost);
        resultHost.appendChild(renderPendingExecution({ tool, commandDef: selectedCmd, params }));
        const res = await executeCommand(tool, selectedCmd, params);
        if (!alive()) return;
        if (res) {
          const okLike = res.status === "ok" || res.status === "warning";
          if (okLike && isSubPage && (selectedCmd.mode === "write" || selectedCmd.mode === "danger")) {
            clearToolResults();
          }
          drawResult(res, selectedCmd);
          if (okLike && isSubPage) {
            resultHost.insertBefore(
              el("div", { class: "row-between callout", style: "margin-bottom:8px" }, [
                el("span", { text: res?.data?.message || `${selectedCmd.label} 已完成，列表数据将在返回后自动刷新。` }),
                el("button", { class: "btn btn-sm btn-primary", text: "← 返回列表", onclick: () => navigate(backTarget) }),
              ]),
              resultHost.firstChild
            );
          }
        }
      },
    });
    const refreshPreview = () => {
      const params = collectParams();
      const parts = [];
      if (selectedCmd.confirm && selectedCmd.previewable) {
        parts.push(el("div", { class: "small muted", text: "将先执行预演命令：" }));
        parts.push(el("pre", { class: "pre-box cmd-line", text: buildCommandPreview({ tool, commandDef: selectedCmd, params, phase: "preview" }) }));
        parts.push(el("div", { class: "small muted", text: "确认后将执行提交命令：" }));
        parts.push(el("pre", { class: "pre-box cmd-line", text: buildCommandPreview({ tool, commandDef: selectedCmd, params, phase: "commit" }) }));
      } else {
        parts.push(el("div", { class: "small muted", text: "点击后将执行命令：" }));
        parts.push(el("pre", { class: "pre-box cmd-line", text: buildCommandPreview({ tool, commandDef: selectedCmd, params, phase: "commit" }) }));
      }
      clear(livePreviewEl);
      livePreviewEl.appendChild(el("details", { class: "collapsible cmd-preview-details" }, [
        el("summary", { text: "实际命令行预览（随参数实时更新）" }),
        el("div", { class: "collapsible-body stack-sm" }, parts),
      ]));
    };
    form.addEventListener("input", refreshPreview);
    form.addEventListener("change", refreshPreview);
    refreshPreview();
    form.addEventListener("wadehub:reset-form", () => {
      initialValues = {};
      renderToolWorkspace(tool.id, selectedCmd.id);
    });
    return form;
  };

  const formCard = el("div", { class: "card stack" }, [
    el("div", { class: "row-between" }, [
      el("div", {}, [
        el("div", { class: "row" }, [
          isSubPage
            ? el("button", { class: "btn btn-sm", text: "← 返回", onclick: () => navigate(backTarget) })
            : null,
          el("h2", { class: "card-title", text: selectedCmd.label }),
          el("span", { class: `badge ${mm.cls}`, text: mm.label }),
          selectedCmd.output === "text" ? el("span", { class: "badge badge-neutral", text: "纯文本" }) : null,
          selectedCmd.cancelable ? el("span", { class: "badge badge-neutral", text: "可取消" }) : null,
        ]),
        el("div", { class: "small muted mono", style: "margin-top:4px", text: `${tool.package} ${selectedCmd.argv.join(" ")}${selectedCmd.description ? " — " + selectedCmd.description : ""}` }),
      ]),
      !isSubPage
        ? el("button", {
            class: `btn btn-sm btn-star${favStarred ? " starred" : ""}`,
            title: favStarred ? "取消置顶" : "加入常用置顶",
            onclick: async () => {
              await toggleFavorite(tool.id, selectedCmd.id);
              renderToolWorkspace(tool.id, selectedCmd.id);
            },
          }, [icon("star", 14), favStarred ? "已置顶" : "置顶"])
        : null,
    ]),
    tool.disabled ? el("div", { class: "callout callout-warn", text: "当前工具已被禁用，无法执行命令。" }) : null,
    selectedCmd.mode === "unverified" ? el("div", { class: "callout callout-warn", text: "此命令为 scaffold 生成的待标注 (unverified) 草稿，需人工审查 manifest 后才可执行。" }) : null,
    drawFormCard(),
    livePreviewEl,
  ]);

  if (!isPageView) {
    rightCol.appendChild(formCard);
  }
  const lastRes = state.lastResults.get(`${tool.id}:${selectedCmd.id}`);
  if (lastRes) {
    drawResult(lastRes, selectedCmd);
  }
  rightCol.appendChild(resultHost);

  ws.appendChild(header);
  ws.appendChild(el("div", { class: "tool-layout" }, [cmdListCard, rightCol]));

  // auto_run view commands (e.g. dashboard) load their data automatically on first open
  if (selectedCmd.auto_run && selectedCmd.view && selectedCmd.mode === "read" && !lastRes) {
    if (tool.disabled || selectedCmd.mode === "unverified") return;
    clear(resultHost);
    resultHost.appendChild(renderPendingExecution({ tool, commandDef: selectedCmd, params: lastParams }));
    try {
      const res = await runRequest(tool, selectedCmd, { params: lastParams, phase: "commit" });
      if (res && res.status && alive()) {
        state.lastResults.set(`${tool.id}:${selectedCmd.id}`, res);
        drawResult(res, selectedCmd);
        renderChrome();
      } else if (alive()) {
        clear(resultHost);
      }
    } catch (err) {
      if (alive()) {
        clear(resultHost);
        resultHost.appendChild(el("div", { class: "callout callout-danger", text: `加载视图失败：${err.message}` }));
      }
    }
  }
}

async function renderRoute() {
  renderChrome();
  renderBanners();
  const route = parseRoute();
  const ws = workspaceEl();
  clear(ws);

  if (route.view === "home") {
    ws.appendChild(renderHomeView());
    return;
  }
  if (route.view === "audit") {
    ws.appendChild(
      renderAuditView({
        tools: state.tools,
        onRefillParams: (tool, command, params) => {
          state.pendingPrefill = { tool, command, params };
          navigate(`#/${tool}/${command}`);
        },
      })
    );
    return;
  }
  if (route.view === "tools") {
    ws.appendChild(
      renderToolsAdminView({
        overlay: state.overlay,
        onRefresh: async () => { await refreshMetadata(); renderChrome(); renderRoute(); },
        toast,
      })
    );
    return;
  }
  if (route.view === "settings") {
    ws.appendChild(
      renderSettingsView({
        overlay: state.overlay,
        onRefresh: async () => { await refreshMetadata(); renderChrome(); },
        onThemeChange: applyTheme,
        toast,
      })
    );
    return;
  }
  if (route.view === "dev") {
    ws.appendChild(renderDevShowcase());
    return;
  }
  if (route.view === "workflow") {
    try {
      const tool = await apiGet(`/api/tools/${encodeURIComponent(route.toolId)}`);
      const wf = (tool.workflows || []).find((w) => w.id === route.workflowId);
      if (!wf) throw new Error("未找到工作流定义");
      ws.appendChild(
        renderWorkflowWizard({
          tool,
          workflow: wf,
          executeCommand,
          onPreviewHtml: previewHtmlArtifactModal,
          theme: effectiveTheme(),
        })
      );
    } catch (err) {
      ws.appendChild(el("div", { class: "callout callout-danger", text: `加载工作流失败：${err.message}` }));
    }
    return;
  }
  if (route.view === "config") {
    try {
      const tool = await apiGet(`/api/tools/${encodeURIComponent(route.toolId)}`);
      ws.appendChild(renderConfigView({ tool, onPreviewHtml: previewHtmlArtifactModal, theme: effectiveTheme() }));
    } catch (err) {
      ws.appendChild(el("div", { class: "callout callout-danger", text: `加载配置摘要失败：${err.message}` }));
    }
    return;
  }
  if (route.view === "tool") {
    await renderToolWorkspace(route.toolId, route.commandId);
  }
}

async function init() {
  applyTheme(state.theme);
  const ok = await bootstrapSession();
  if (!ok) {
    clear(workspaceEl()).appendChild(
      el("div", { class: "card stack-sm", style: "max-width:560px;margin:48px auto" }, [
        el("h2", { class: "card-title", text: "未建立安全会话" }),
        el("p", { class: "muted", text: "请通过 wadehub.cmd 启动并打开一次性引导链接访问 WadeCliHub。" }),
      ])
    );
    return;
  }

  await refreshMetadata();
  if (state.overlay?.settings?.theme && !localStorage.getItem("wadehub_theme")) {
    applyTheme(state.overlay.settings.theme);
  }

  startPresence({
    onStatus: (status) => {
      state.sseStatus = status;
      renderChrome();
    },
    onTask: (taskSnap) => {
      if (["queued", "running"].includes(taskSnap.status)) {
        state.activeTasks.set(taskSnap.task_id, taskSnap);
      } else {
        state.activeTasks.delete(taskSnap.task_id);
      }
      renderTaskTray();
    },
    onWatch: (evt) => {
      if (evt?.tool) {
        state.changedTools.add(evt.tool);
        renderBanners();
      }
    },
    onShutdown: () => {
      state.serverStopped = true;
      renderBanners();
    },
  });

  window.addEventListener("hashchange", renderRoute);
  window.addEventListener("wadehub:activity", () => {
    if (!state.serverStopped) renderChrome();
  });
  window.addEventListener("keydown", (evt) => {
    if ((evt.ctrlKey || evt.metaKey) && evt.key.toLowerCase() === "k") {
      evt.preventDefault();
      openSearchModal();
    }
  });

  await renderRoute();
}

init();
