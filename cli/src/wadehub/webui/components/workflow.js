// Linear workflow wizard with {input.name} and {stepId.json_path} binding + sessionStorage resume.

import { clear, el, getByDotPath, renderExecutionResult } from "../render.js";
import { buildCommandForm } from "./form.js";

function resolveBinding(template, context) {
  if (typeof template !== "string") return { value: template, missing: false };
  const exact = template.match(/^\{([a-z0-9_-]+)\.([A-Za-z0-9_.-]+)\}$/);
  if (exact) {
    const [, scope, path] = exact;
    const base = scope === "input" ? context.inputs : context.stepResults[scope]?.data;
    const val = getByDotPath(base, path);
    return { value: val, missing: val === undefined || val === null || val === "" };
  }
  let missing = false;
  const resolved = template.replace(/\{([a-z0-9_-]+)\.([A-Za-z0-9_.-]+)\}/g, (_, scope, path) => {
    const base = scope === "input" ? context.inputs : context.stepResults[scope]?.data;
    const val = getByDotPath(base, path);
    if (val === undefined || val === null || val === "") {
      missing = true;
      return "";
    }
    return String(val);
  });
  return { value: resolved, missing };
}

export function renderWorkflowWizard({ tool, workflow, executeCommand, onPreviewHtml, theme }) {
  const storageKey = `wadehub_wf_${tool.id}_${workflow.id}`;
  let state = { activeIndex: 0, inputs: {}, stepResults: {} };
  try {
    const saved = sessionStorage.getItem(storageKey);
    if (saved) state = { ...state, ...JSON.parse(saved) };
  } catch { /* ignore */ }

  const persist = () => {
    try {
      sessionStorage.setItem(storageKey, JSON.stringify({
        activeIndex: state.activeIndex,
        inputs: state.inputs,
        stepResults: Object.fromEntries(
          Object.entries(state.stepResults).map(([k, v]) => [k, { status: v.status, data: v.data, artifacts: v.artifacts, finished_at: v.finished_at }])
        ),
      }));
    } catch { /* ignore quota */ }
  };

  const cmdMap = new Map(tool.commands.map((c) => [c.id, c]));
  const root = el("div", { class: "stack" });

  function draw() {
    clear(root);
    root.appendChild(
      el("div", { class: "page-header" }, [
        el("div", {}, [
          el("h1", { class: "page-title", text: workflow.label }),
          el("p", { class: "page-subtitle", text: workflow.description || "线性向导流程，刷新页面可继续当前步骤。" }),
        ]),
        el("div", { class: "row" }, [
          el("a", { class: "btn", href: `#/${tool.id}`, text: `返回 ${tool.name}` }),
          el("button", {
            class: "btn",
            text: "重置向导",
            onclick: () => {
              state = { activeIndex: 0, inputs: {}, stepResults: {} };
              sessionStorage.removeItem(storageKey);
              draw();
            },
          }),
        ]),
      ])
    );

    // Top-level workflow inputs
    if (Array.isArray(workflow.inputs) && workflow.inputs.length > 0) {
      const inpCard = el("div", { class: "card stack-sm" }, [el("h3", { class: "card-title", text: "流程输入" })]);
      const grid = el("div", { class: "form-grid" });
      for (const inp of workflow.inputs) {
        const inputEl = el("input", {
          class: "input mono",
          type: "text",
          value: state.inputs[inp.name] || "",
          placeholder: (inp.path_root || []).join(" / ") || inp.label,
        });
        inputEl.addEventListener("input", () => {
          state.inputs[inp.name] = inputEl.value;
          persist();
        });
        grid.appendChild(
          el("div", { class: "field field-full" }, [
            el("label", { class: "field-label" }, [inp.label, inp.required ? el("span", { class: "field-req", text: "*" }) : null]),
            inputEl,
            inp.path_root ? el("div", { class: "field-help mono", text: `允许目录: ${inp.path_root.join(", ")}` }) : null,
          ])
        );
      }
      inpCard.appendChild(grid);
      root.appendChild(inpCard);
    }

    // Stepper
    const stepper = el("div", { class: "stepper" });
    workflow.steps.forEach((step, idx) => {
      const done = state.stepResults[step.id]?.status === "ok";
      const depsMet = (step.depends || []).every((d) => state.stepResults[d]?.status === "ok");
      stepper.appendChild(
        el("button", {
          class: `step-pill${idx === state.activeIndex ? " active" : ""}${done ? " done" : ""}`,
          text: `${done ? "✓ " : ""}${step.label}`,
          disabled: !depsMet && idx > state.activeIndex,
          onclick: () => { state.activeIndex = idx; persist(); draw(); },
        })
      );
    });
    root.appendChild(stepper);

    const step = workflow.steps[state.activeIndex];
    const cmdDef = cmdMap.get(step.command);
    if (!cmdDef) {
      root.appendChild(el("div", { class: "callout callout-danger", text: `步骤引用的命令不存在: ${step.command}` }));
      return;
    }

    const lockedParams = {};
    const missingBindings = [];
    for (const [k, tpl] of Object.entries(step.params || {})) {
      const { value, missing } = resolveBinding(tpl, state);
      if (missing) missingBindings.push(`${k} ← ${tpl}`);
      else lockedParams[k] = value;
    }

    const stepCard = el("div", { class: "card stack" }, [
      el("div", { class: "row-between" }, [
        el("h3", { class: "card-title", text: step.label }),
        el("span", { class: "badge badge-accent mono", text: cmdDef.argv.join(" ") }),
      ]),
    ]);

    if (missingBindings.length > 0) {
      stepCard.appendChild(
        el("div", {
          class: "callout callout-warn",
          text: `等待前置参数解析：${missingBindings.join("，")}。请先完成前置步骤或填写上方流程输入。`,
        })
      );
    }

    if (Object.keys(lockedParams).length > 0) {
      stepCard.appendChild(
        el("div", {
          class: "callout callout-info mono",
          text: `已自动绑定参数：${JSON.stringify(lockedParams)}`,
        })
      );
    }

    const { form } = buildCommandForm({
      tool,
      commandDef: cmdDef,
      lockedParams,
      onSubmit: async (params) => {
        if (missingBindings.length > 0) return;
        const result = await executeCommand(tool, cmdDef, { ...params, ...lockedParams });
        if (result) {
          state.stepResults[step.id] = result;
          if (result.status === "ok" && state.activeIndex < workflow.steps.length - 1) {
            state.activeIndex += 1;
          }
          persist();
          draw();
        }
      },
    });
    if (missingBindings.length > 0) {
      const btn = form.querySelector("button[type='submit']");
      if (btn) btn.disabled = true;
    }
    stepCard.appendChild(form);
    root.appendChild(stepCard);

    const prevRes = state.stepResults[step.id];
    if (prevRes) {
      root.appendChild(renderExecutionResult(prevRes, { commandDef: cmdDef, toolId: tool.id, onPreviewHtml, theme }));
    }
  }

  draw();
  return root;
}
