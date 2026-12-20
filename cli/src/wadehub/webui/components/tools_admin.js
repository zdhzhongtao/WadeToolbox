// Tool management (overlay CRUD), read-only config_view, and global settings views.

import { apiGet, apiPost, apiPut } from "../api.js";
import { icon } from "../icons.js";
import { clear, el, renderExecutionResult } from "../render.js";
import { confirmDialog } from "./modal.js";

export function renderToolsAdminView({ overlay, onRefresh, toast }) {
  const root = el("div", { class: "stack" });
  const listWrap = el("div", { class: "stack" });
  const customInp = el("input", {
    class: "input mono grow",
    type: "text",
    placeholder: "输入外部 web_manifest.json 绝对路径（如 D:\\tools\\mycli\\web_manifest.json）",
  });

  async function saveOverlay(patch, msg) {
    try {
      await apiPut("/api/overlay", patch);
      toast?.(msg, "ok");
      await onRefresh?.();
    } catch (err) {
      toast?.(`保存失败：${err.message}`, "danger");
    }
  }

  async function loadAll() {
    clear(listWrap);
    let allTools = [];
    try {
      const res = await apiGet("/api/tools?include_removed=1");
      allTools = res.tools || [];
    } catch (err) {
      listWrap.appendChild(el("div", { class: "callout callout-danger", text: `加载工具失败：${err.message}` }));
      return;
    }
    const ovTools = overlay?.tools || {};

    allTools.forEach((tool, idx) => {
      const ov = ovTools[tool.id] || {};
      const aliasInp = el("input", { class: "input", type: "text", value: tool.alias || "", placeholder: `默认: ${tool.raw_name}`, style: "max-width:200px" });
      const extraArtInp = el("input", {
        class: "input mono grow",
        type: "text",
        value: (tool.extra_artifact_dirs || []).join("; "),
        placeholder: "额外允许产物目录（分号分隔绝对路径）",
      });
      const extraRootInp = el("input", {
        class: "input mono grow",
        type: "text",
        value: (tool.extra_path_roots || []).join("; "),
        placeholder: "额外允许路径参数根目录（分号分隔绝对路径）",
      });

      const healthBadge = tool.health?.status === "ok"
        ? el("span", { class: "badge badge-ok", text: "健康" })
        : el("span", { class: "badge badge-danger", text: "异常" });

      const moveOrder = async (delta) => {
        const targetIdx = idx + delta;
        if (targetIdx < 0 || targetIdx >= allTools.length) return;
        const nextList = [...allTools];
        const [moved] = nextList.splice(idx, 1);
        nextList.splice(targetIdx, 0, moved);
        const toolsPatch = {};
        nextList.forEach((t, i) => {
          toolsPatch[t.id] = { ...(ovTools[t.id] || {}), order: (i + 1) * 10 };
        });
        await saveOverlay({ tools: toolsPatch }, "已更新工具排序");
      };

      const card = el("div", { class: "card stack-sm" }, [
        el("div", { class: "row-between" }, [
          el("div", { class: "row" }, [
            el("div", { class: "tool-icon-lg", style: `background:${tool.color || "#6366f1"}` }, icon(tool.icon || "terminal", 20)),
            el("div", {}, [
              el("div", { class: "row" }, [
                el("strong", { text: tool.name }),
                el("span", { class: "badge badge-neutral mono", text: tool.id }),
                el("span", { class: "badge badge-info", text: tool.source === "custom" ? "外部登记" : "自动发现" }),
                healthBadge,
                tool.hidden ? el("span", { class: "badge badge-neutral", text: "已隐藏" }) : null,
                tool.disabled ? el("span", { class: "badge badge-warn", text: "已禁用" }) : null,
                tool.removed ? el("span", { class: "badge badge-danger", text: "已移出（墓碑）" }) : null,
              ]),
              el("div", { class: "small muted", text: `${tool.description} · ${tool.command_count} 条命令` }),
            ]),
          ]),
          el("div", { class: "row" }, [
            el("button", { class: "btn btn-sm", text: "上移", disabled: idx === 0, onclick: () => moveOrder(-1) }),
            el("button", { class: "btn btn-sm", text: "下移", disabled: idx === allTools.length - 1, onclick: () => moveOrder(1) }),
            el("button", {
              class: "btn btn-sm",
              text: tool.hidden ? "显示" : "隐藏",
              onclick: () => saveOverlay({ tools: { [tool.id]: { ...ov, hidden: !tool.hidden } } }, tool.hidden ? "已恢复导航显示" : "已从左侧导航隐藏"),
            }),
            el("button", {
              class: "btn btn-sm",
              text: tool.disabled ? "启用" : "禁用",
              onclick: async () => {
                if (!tool.disabled) {
                  const ok = await confirmDialog({
                    title: `禁用工具：${tool.name}`,
                    description: "禁用后，所有针对该工具的执行请求将返回 409 TOOL_DISABLED。",
                    confirmLabel: "确认禁用",
                    danger: false,
                  });
                  if (!ok) return;
                }
                await saveOverlay({ tools: { [tool.id]: { ...ov, disabled: !tool.disabled } } }, tool.disabled ? "已启用工具" : "已禁用工具");
              },
            }),
            tool.removed
              ? el("button", {
                  class: "btn btn-sm btn-primary",
                  text: "恢复",
                  onclick: () => saveOverlay({ tools: { [tool.id]: { ...ov, removed: false } } }, "已恢复工具"),
                })
              : el("button", {
                  class: "btn btn-sm btn-danger",
                  text: "移除",
                  onclick: async () => {
                    const isCustom = tool.source === "custom";
                    const ok = await confirmDialog({
                      title: isCustom ? `取消登记：${tool.name}` : `移出工具：${tool.name}`,
                      description: isCustom
                        ? "将从覆盖层 custom_tools 中移除该外部清单引用，不会删除任何磁盘文件。"
                        : "自动发现工具仅写入 removed 墓碑（可随时一键恢复），绝不删除 CLI 文件。",
                      confirmLabel: "确认移除",
                      danger: true,
                    });
                    if (!ok) return;
                    if (isCustom) {
                      const nextCustom = (overlay?.custom_tools || []).filter((c) => c.id !== tool.id);
                      await saveOverlay({ custom_tools: nextCustom }, "已移除外部工具登记");
                    } else {
                      await saveOverlay({ tools: { [tool.id]: { ...ov, removed: true } } }, "已移出工具（可随时恢复）");
                    }
                  },
                }),
          ]),
        ]),
        tool.health?.issues?.length
          ? el("div", { class: "callout callout-danger small", text: `健康问题：${tool.health.issues.join("；")}` })
          : null,
        el("div", { class: "row" }, [
          el("span", { class: "small muted", text: "显示别名" }),
          aliasInp,
          el("button", {
            class: "btn btn-sm",
            text: "保存别名",
            onclick: () => saveOverlay({ tools: { [tool.id]: { ...ov, alias: aliasInp.value.trim() } } }, "别名已保存"),
          }),
        ]),
        el("details", { class: "collapsible" }, [
          el("summary", { text: "扩展白名单目录（extra_artifact_dirs / extra_path_roots）" }),
          el("div", { class: "collapsible-body stack-sm" }, [
            el("div", { class: "field" }, [el("label", { class: "field-label small", text: "额外产物目录 (extra_artifact_dirs)" }), extraArtInp]),
            el("div", { class: "field" }, [el("label", { class: "field-label small", text: "额外允许路径参数根目录 (extra_path_roots)" }), extraRootInp]),
            el("div", { class: "row" }, [
              el("button", {
                class: "btn btn-sm btn-primary",
                text: "保存扩展目录",
                onclick: async () => {
                  const ok = await confirmDialog({
                    title: "更新目录白名单",
                    description: "追加的目录须为本机已存在的绝对目录，且不允许添加盘符根或系统目录。",
                    confirmLabel: "确认保存",
                  });
                  if (!ok) return;
                  const splitDirs = (s) => s.split(";").map((x) => x.trim()).filter(Boolean);
                  await saveOverlay({
                    tools: {
                      [tool.id]: {
                        ...ov,
                        extra_artifact_dirs: splitDirs(extraArtInp.value),
                        extra_path_roots: splitDirs(extraRootInp.value),
                      },
                    },
                  }, "扩展白名单目录已保存");
                },
              }),
            ]),
          ]),
        ]),
      ]);
      listWrap.appendChild(card);
    });
  }

  root.appendChild(
    el("div", { class: "page-header" }, [
      el("div", {}, [
        el("h1", { class: "page-title", text: "工具管理" }),
        el("p", { class: "page-subtitle", text: "自动发现同级 CLI 清单并叠加本地覆盖层，所有操作绝不删除或修改任何 CLI 源码。" }),
      ]),
      el("div", { class: "row" }, [
        el("button", {
          class: "btn btn-primary",
          text: "重扫并健康探测",
          onclick: async () => {
            try {
              await apiPost("/api/tools/rescan", { probe: true });
              toast?.("已完成重扫与 --help 探测", "ok");
              await onRefresh?.();
            } catch (err) {
              toast?.(`重扫失败：${err.message}`, "danger");
            }
          },
        }),
      ]),
    ])
  );

  root.appendChild(
    el("div", { class: "card stack-sm" }, [
      el("strong", { text: "手动登记外部清单" }),
      el("div", { class: "row" }, [
        customInp,
        el("button", {
          class: "btn btn-primary",
          text: "添加工具",
          onclick: async () => {
            const mpath = customInp.value.trim();
            if (!mpath) return;
            const nextCustom = [...(overlay?.custom_tools || []), { id: "pending", manifest: mpath }];
            await saveOverlay({ custom_tools: nextCustom }, "外部清单已校验并登记");
            customInp.value = "";
          },
        }),
      ]),
    ])
  );
  root.appendChild(listWrap);
  loadAll();
  return root;
}

export function renderSettingsView({ overlay, onRefresh, onThemeChange, toast }) {
  const s = overlay?.settings || {};
  const fields = [
    ["theme", "界面主题", "select", ["system", "light", "dark"]],
    ["port", "首选监听端口（重启生效）", "number", null],
    ["max_concurrent_tasks", "最大并发任务数 (1-8)", "number", null],
    ["sync_wait_ms", "同步等待窗口 ms (100-10000)", "number", null],
    ["heartbeat_grace_sec", "异常断连退出宽限秒数", "number", null],
    ["startup_idle_sec", "启动无访客退出秒数", "number", null],
    ["audit_retention_days", "审计日志保留天数", "number", null],
    ["audit_max_entries", "审计日志最大条数", "number", null],
  ];
  const inputs = {};
  const grid = el("div", { class: "form-grid" });
  for (const [key, label, kind, options] of fields) {
    let inp;
    if (kind === "select") {
      inp = el("select", { class: "select" }, options.map((o) => el("option", { value: o, text: o, selected: s[key] === o })));
    } else {
      inp = el("input", { class: "input", type: "number", value: String(s[key] ?? "") });
    }
    inputs[key] = inp;
    grid.appendChild(el("div", { class: "field" }, [el("label", { class: "field-label", text: label }), inp]));
  }
  const saveBtn = el("button", {
    class: "btn btn-primary",
    text: "保存设置",
    onclick: async () => {
      const next = {};
      for (const [key, , kind] of fields) {
        next[key] = kind === "select" ? inputs[key].value : parseInt(inputs[key].value, 10);
      }
      try {
        await apiPut("/api/overlay", { settings: next });
        onThemeChange?.(next.theme);
        toast?.("设置已保存", "ok");
        await onRefresh?.();
      } catch (err) {
        toast?.(`保存失败：${err.message}`, "danger");
      }
    },
  });

  return el("div", { class: "stack" }, [
    el("div", { class: "page-header" }, [
      el("div", {}, [
        el("h1", { class: "page-title", text: "系统设置" }),
        el("p", { class: "page-subtitle", text: "设置持久化保存于 %APPDATA%\\WadeCliHub\\overlay.json。" }),
      ]),
    ]),
    el("div", { class: "card stack" }, [grid, el("div", { class: "row" }, [saveBtn])]),
  ]);
}

export function renderConfigView({ tool, onPreviewHtml, theme }) {
  const root = el("div", { class: "stack" });
  const items = tool.config_view || [];
  const cmdMap = new Map(tool.commands.map((c) => [c.id, c]));

  root.appendChild(
    el("div", { class: "page-header" }, [
      el("div", {}, [
        el("h1", { class: "page-title", text: `${tool.name} · 配置摘要（只读）` }),
        el("p", { class: "page-subtitle", text: "v1 不直接改写各 CLI 的 TOML 文件，通过只读命令查看摘要并可跳转对应变更命令。" }),
      ]),
      el("a", { class: "btn", href: `#/${tool.id}`, text: "返回命令工作台" }),
    ])
  );

  if (items.length === 0) {
    root.appendChild(el("div", { class: "callout", text: "该工具清单暂未声明 config_view 项。" }));
    return root;
  }

  for (const cv of items) {
    const body = el("div", { class: "muted", text: "正在调用只读命令加载…" });
    const actions = el("div", { class: "row" });
    if (cv.action_command && cmdMap.has(cv.action_command)) {
      actions.appendChild(
        el("a", {
          class: "btn btn-sm btn-primary",
          href: `#/${tool.id}/${cv.action_command}`,
          text: cv.action_label || `前往 ${cmdMap.get(cv.action_command).label}`,
        })
      );
    }
    const card = el("div", { class: "card stack-sm" }, [
      el("div", { class: "row-between" }, [
        el("div", {}, [
          el("h3", { class: "card-title", text: cv.label }),
          cv.path ? el("div", { class: "small muted mono", text: `配置文件参考: ${cv.path}` }) : null,
        ]),
        actions,
      ]),
      body,
    ]);
    root.appendChild(card);

    apiPost("/api/run", {
      tool: tool.id,
      command: cv.command,
      params: cv.params || {},
      phase: "commit",
    }).then((res) => {
      clear(body);
      if (res.task_id && !res.finished_at) {
        body.textContent = `异步任务已启动 (${res.task_id})，请到命令页查看。`;
        return;
      }
      body.appendChild(renderExecutionResult(res, { commandDef: cmdMap.get(cv.command), toolId: tool.id, onPreviewHtml, theme }));
    }).catch((err) => {
      clear(body);
      body.appendChild(el("div", { class: "callout callout-danger", text: `读取失败：${err.message}` }));
    });
  }
  return root;
}
