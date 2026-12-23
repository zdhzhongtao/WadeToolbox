// Dynamic form generator driven by manifest params, show_when, options_from, and path validation.

import { apiPost } from "../api.js";
import { clear, el } from "../render.js";

function extractVarNames(obj) {
  const names = new Set();
  const re = /\{([A-Za-z_][A-Za-z0-9_]*)\}/g;
  const walk = (v) => {
    if (typeof v === "string") {
      let m;
      while ((m = re.exec(v)) !== null) names.add(m[1]);
    } else if (v && typeof v === "object") {
      Object.values(v).forEach(walk);
    }
  };
  walk(obj);
  return Array.from(names);
}

export function buildCommandForm({ tool, commandDef, initialValues = {}, lockedParams = {}, onSubmit }) {
  const values = {};
  for (const p of commandDef.params || []) {
    if (lockedParams[p.name] !== undefined) {
      values[p.name] = lockedParams[p.name];
    } else if (initialValues[p.name] !== undefined) {
      values[p.name] = initialValues[p.name];
    } else if (p.default !== undefined && p.required) {
      values[p.name] = p.default;
    } else if (p.type === "bool") {
      values[p.name] = Boolean(p.default);
    } else {
      values[p.name] = "";
    }
  }

  const form = el("form", { class: "stack" });
  const grid = el("div", { class: "form-grid" });
  const fieldEls = new Map();
  const dynControllers = [];

  function syncVisibility() {
    for (const p of commandDef.params || []) {
      const f = fieldEls.get(p.name);
      if (!f) continue;
      if (p.show_when) {
        const curVal = values[p.show_when.param];
        f.classList.toggle("hidden", String(curVal ?? "") !== String(p.show_when.equals ?? ""));
      }
    }
  }

  function refreshDependents(changedName) {
    for (const ctrl of dynControllers) {
      if (ctrl.deps.includes(changedName)) ctrl.load(false);
    }
  }

  for (const p of commandDef.params || []) {
    const isLocked = lockedParams[p.name] !== undefined;
    const isFull = p.type === "text" || p.type === "path" || p.multiple;
    const field = el("div", { class: `field${isFull ? " field-full" : ""}` });
    fieldEls.set(p.name, field);

    const labelRow = el("label", { class: "field-label" }, [
      p.label,
      p.required ? el("span", { class: "field-req", text: "*" }) : null,
      p.risk === "danger" ? el("span", { class: "badge badge-danger", text: "高风险" }) : null,
      p.flag ? el("span", { class: "small muted mono", text: p.flag }) : null,
    ]);
    if (p.type !== "bool") field.appendChild(labelRow);

    if (p.type === "bool") {
      const cb = el("input", { type: "checkbox", checked: Boolean(values[p.name]), disabled: isLocked });
      cb.addEventListener("change", () => {
        values[p.name] = cb.checked;
        syncVisibility();
        refreshDependents(p.name);
      });
      field.appendChild(
        el("label", { class: `checkbox-row${p.risk === "danger" ? " danger-row" : ""}` }, [
          cb,
          el("span", { text: p.label }),
          p.risk === "danger" ? el("span", { class: "badge badge-danger", text: "高风险" }) : null,
          p.flag ? el("span", { class: "small muted mono", text: p.flag }) : null,
        ])
      );
    } else if (p.options_from) {
      const container = el("div", { class: "stack-sm" });
      const row = el("div", { class: "row" });
      const statusMsg = el("span", { class: "field-help" });
      const deps = extractVarNames(p.options_from);

      const load = async (forceRefresh) => {
        clear(row);
        statusMsg.textContent = "正在加载动态选项…";
        try {
          const res = await apiPost("/api/options", {
            tool: tool.id,
            command: commandDef.id,
            param: p.name,
            args: values,
            refresh: forceRefresh,
          });
          if (res.needs_dependency) {
            const sel = el("select", { class: "select grow", disabled: true }, [
              el("option", { value: "", text: res.message || "请先选择前置依赖参数" }),
            ]);
            row.appendChild(sel);
            statusMsg.textContent = res.message || "";
            return;
          }
          if (!res.ok || res.degraded) {
            // Automatic fallback to text input when dynamic fetch fails
            const inp = el("input", {
              class: "input grow",
              type: "text",
              value: values[p.name] || "",
              placeholder: p.placeholder || "动态选项失败，已降级为手动输入",
              disabled: isLocked,
            });
            inp.addEventListener("input", () => { values[p.name] = inp.value; });
            row.appendChild(inp);
            statusMsg.textContent = `已降级为手动输入：${res.error || "取数失败"}`;
            return;
          }
          const sel = el("select", { class: "select grow", disabled: isLocked });
          sel.appendChild(el("option", { value: "", text: p.required ? "请选择…" : "（默认 / 留空）" }));
          for (const item of res.items || []) {
            const text = item.description ? `${item.label} — ${item.description}` : item.label;
            sel.appendChild(el("option", { value: item.value, text, selected: String(values[p.name]) === String(item.value) }));
          }
          sel.addEventListener("change", () => {
            values[p.name] = sel.value;
            syncVisibility();
            refreshDependents(p.name);
          });
          const refreshBtn = el("button", {
            type: "button",
            class: "btn btn-sm",
            text: "刷新选项",
            disabled: isLocked,
            onclick: () => load(true),
          });
          row.appendChild(sel);
          row.appendChild(refreshBtn);
          statusMsg.textContent = (res.items || []).length === 0 ? "当前无可选条目" : `共 ${res.items.length} 个动态选项`;
        } catch (err) {
          const inp = el("input", {
            class: "input grow",
            type: "text",
            value: values[p.name] || "",
            placeholder: "动态选项请求失败，可手动输入",
            disabled: isLocked,
          });
          inp.addEventListener("input", () => { values[p.name] = inp.value; });
          row.appendChild(inp);
          statusMsg.textContent = `已降级：${err.message}`;
        }
      };

      dynControllers.push({ deps, load });
      container.appendChild(row);
      container.appendChild(statusMsg);
      field.appendChild(container);
    } else if (p.type === "enum" && Array.isArray(p.enum)) {
      const sel = el("select", { class: "select", disabled: isLocked });
      if (!p.required || p.default === undefined) {
        sel.appendChild(el("option", { value: "", text: p.required ? "请选择…" : "（默认 / 不指定）" }));
      }
      for (const opt of p.enum) {
        sel.appendChild(el("option", { value: opt, text: opt, selected: String(values[p.name]) === String(opt) }));
      }
      sel.addEventListener("change", () => {
        values[p.name] = sel.value;
        syncVisibility();
        refreshDependents(p.name);
      });
      field.appendChild(sel);
    } else if (p.type === "text") {
      const ta = el("textarea", {
        class: "textarea",
        placeholder: p.placeholder || "",
        disabled: isLocked,
      });
      ta.value = values[p.name] || "";
      ta.addEventListener("input", () => { values[p.name] = ta.value; });
      field.appendChild(ta);
    } else if (p.type === "path") {
      const inp = el("input", {
        class: "input mono grow",
        type: "text",
        value: values[p.name] || "",
        placeholder: p.placeholder || "输入允许目录内的绝对路径",
        disabled: isLocked,
      });
      const feedback = el("div", { class: "field-help" });
      const checkBtn = el("button", {
        type: "button",
        class: "btn btn-sm",
        text: "校验路径",
        disabled: isLocked,
        onclick: async () => {
          feedback.textContent = "正在校验…";
          try {
            const res = await apiPost("/api/path/validate", {
              tool: tool.id,
              command: commandDef.id,
              param: p.name,
              value: inp.value,
            });
            feedback.textContent = res.valid ? `通过：${res.resolved}` : `未通过：${res.message}`;
            feedback.style.color = res.valid ? "var(--ok)" : "var(--danger)";
          } catch (err) {
            feedback.textContent = `校验失败：${err.message}`;
            feedback.style.color = "var(--danger)";
          }
        },
      });
      inp.addEventListener("input", () => { values[p.name] = inp.value; feedback.style.color = ""; });
      field.appendChild(el("div", { class: "row" }, [inp, checkBtn]));
      const roots = [...(p.path_root || []), ...(tool.extra_path_roots || [])];
      if (roots.length > 0) {
        const chips = el("div", { class: "row" });
        for (const r of roots) {
          chips.appendChild(el("span", {
            class: "chip mono",
            text: `允许: ${r}`,
            title: "点击填入目录模板",
            onclick: () => { if (!isLocked && !inp.value) { inp.value = r; values[p.name] = r; } },
          }));
        }
        field.appendChild(chips);
      }
      field.appendChild(feedback);
    } else if (p.sensitive) {
      const inp = el("input", {
        class: "input mono grow",
        type: "password",
        autocomplete: "off",
        spellcheck: "false",
        value: values[p.name] ?? "",
        placeholder: p.placeholder || "敏感内容（提交后自动脱敏）",
        disabled: isLocked,
      });
      const toggleBtn = el("button", {
        type: "button",
        class: "btn btn-sm",
        text: "显示",
        disabled: isLocked,
        onclick: () => {
          const showing = inp.type === "text";
          inp.type = showing ? "password" : "text";
          toggleBtn.textContent = showing ? "显示" : "隐藏";
        },
      });
      inp.addEventListener("input", () => {
        values[p.name] = inp.value;
        syncVisibility();
        refreshDependents(p.name);
      });
      field.appendChild(el("div", { class: "row" }, [inp, toggleBtn]));
    } else {
      const inpType = p.type === "date" ? "date" : (p.type === "int" || p.type === "number" ? "number" : "text");
      const inp = el("input", {
        class: "input",
        type: inpType,
        step: p.type === "number" ? "any" : (p.type === "int" ? "1" : undefined),
        value: Array.isArray(values[p.name]) ? values[p.name].join(",") : (values[p.name] ?? ""),
        placeholder: p.placeholder || (p.multiple ? "多个值用逗号分隔" : (p.default !== undefined ? `默认: ${p.default}` : "")),
        disabled: isLocked,
      });
      inp.addEventListener("input", () => {
        if (p.multiple) {
          values[p.name] = inp.value.split(",").map((s) => s.trim()).filter(Boolean);
        } else if (p.type === "int") {
          values[p.name] = inp.value === "" ? "" : parseInt(inp.value, 10);
        } else if (p.type === "number") {
          values[p.name] = inp.value === "" ? "" : parseFloat(inp.value);
        } else {
          values[p.name] = inp.value;
        }
        syncVisibility();
        refreshDependents(p.name);
      });
      field.appendChild(inp);
    }

    if (p.help) field.appendChild(el("div", { class: "field-help", text: p.help }));
    grid.appendChild(field);
  }

  if ((commandDef.params || []).length > 0) {
    form.appendChild(grid);
  } else {
    form.appendChild(el("div", { class: "small muted", text: "该命令无需额外参数，可直接执行。" }));
  }

  function collectParams() {
    const out = {};
    for (const p of commandDef.params || []) {
      const v = values[p.name];
      if (p.type === "bool") {
        if (v === true) out[p.name] = true;
      } else if (Array.isArray(v)) {
        if (v.length > 0) out[p.name] = v;
      } else if (v !== "" && v !== undefined && v !== null) {
        out[p.name] = v;
      }
    }
    return out;
  }

  const submitBtn = el("button", {
    type: "submit",
    class: `btn ${commandDef.mode === "danger" ? "btn-danger" : "btn-primary"}`,
    disabled: commandDef.mode === "unverified",
    text: commandDef.mode === "unverified"
      ? "待标注（不可执行）"
      : (commandDef.confirm && commandDef.previewable ? "预演并确认" : (commandDef.confirm ? "确认后执行" : "执行")),
  });
  const resetBtn = el("button", {
    type: "button",
    class: "btn",
    text: "重置表单",
    onclick: () => {
      for (const p of commandDef.params || []) {
        if (lockedParams[p.name] !== undefined) continue;
        values[p.name] = p.type === "bool" ? false : "";
      }
      const ev = new CustomEvent("wadehub:reset-form", { bubbles: true });
      form.dispatchEvent(ev);
    },
  });
  const busyHint = el("span", { class: "small muted", text: "" });

  let submitting = false;
  form.addEventListener("submit", async (evt) => {
    evt.preventDefault();
    if (submitting || commandDef.mode === "unverified") return;
    submitting = true;
    const origText = submitBtn.textContent;
    submitBtn.disabled = true;
    submitBtn.textContent = "执行中…";
    busyHint.textContent = "已提交执行，请稍候…";
    try {
      await onSubmit?.(collectParams());
    } finally {
      submitting = false;
      submitBtn.disabled = commandDef.mode === "unverified";
      submitBtn.textContent = origText;
      busyHint.textContent = "";
    }
  });
  form.appendChild(el("div", { class: "row" }, [submitBtn, resetBtn, busyHint]));

  syncVisibility();
  for (const ctrl of dynControllers) ctrl.load(false);

  return { form, collectParams, refreshDynamic: () => dynControllers.forEach((c) => c.load(true)) };
}
