// Client-side mirror of wadehub.dispatcher.build_command_argv for live command preview.
// The final authoritative command line always comes back from the server in result.command_line.

function quoteArg(arg) {
  const s = String(arg ?? "");
  if (s === "" || /[\s"'`$&|<>()^;,]/.test(s)) {
    return `"${s.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;
  }
  return s;
}

export function formatArgv(argv) {
  return (argv || []).map(quoteArg).join(" ");
}

export function buildClientArgv({ tool, commandDef, params = {}, phase = "commit", escalate = [] }) {
  const pkg = tool?.package || "<package>";
  const argv = ["python", "-P", "-X", "utf8", "-B", "-m", pkg, ...(commandDef.argv || [])];

  for (const p of commandDef.params || []) {
    if (p.hidden || p.kind === "positional" || !(p.name in params)) continue;
    const val = params[p.name];
    if (p.kind === "flag") {
      if (val) argv.push(p.flag);
      continue;
    }
    if (p.kind !== "option") continue;
    const items = p.multiple
      ? (Array.isArray(val) ? val : String(val).split(p.join || ",").filter(Boolean))
      : [val];
    if (p.multiple && p.join) {
      const joined = items.map(String).join(p.join);
      if (joined.startsWith("-")) argv.push(`${p.flag}=${joined}`);
      else argv.push(p.flag, joined);
      continue;
    }
    for (const item of items) {
      const s = p.sensitive ? "<masked>" : String(item);
      if (s.startsWith("-")) argv.push(`${p.flag}=${s}`);
      else argv.push(p.flag, s);
    }
  }

  if (phase === "preview") {
    argv.push(...(commandDef.preview_args || []));
  } else {
    argv.push(...(commandDef.commit_args || []));
    const escOrder = (commandDef.escalations || []).map((e) => e.flag);
    const escSet = new Set(escalate);
    for (const flag of escOrder) {
      if (escSet.has(flag)) argv.push(flag);
    }
  }
  if ((commandDef.output || "json") === "json") argv.push("--json");
  argv.push(...(commandDef.inject_args || []));

  const posDefs = (commandDef.params || [])
    .filter((p) => !p.hidden && p.kind === "positional")
    .sort((a, b) => (a.position ?? 0) - (b.position ?? 0));
  const posTokens = [];
  for (const p of posDefs) {
    if (!(p.name in params)) continue;
    const val = params[p.name];
    if (p.multiple) {
      const items = Array.isArray(val) ? val : String(val).split(p.join || ",").filter(Boolean);
      if (p.join) posTokens.push(items.join(p.join));
      else posTokens.push(...items.map(String));
    } else {
      posTokens.push(String(val));
    }
  }
  if (posTokens.length > 0) {
    argv.push("--", ...posTokens);
  }
  return argv;
}

export function buildCommandPreview({ tool, commandDef, params, phase = "commit", escalate = [] }) {
  return formatArgv(buildClientArgv({ tool, commandDef, params, phase, escalate }));
}
