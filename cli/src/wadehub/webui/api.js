// API gateway client, session bootstrap, SSE presence stream, heartbeat, and bye beacon.

let csrfToken = "";
let clientId = `c_${Math.random().toString(16).slice(2, 10)}${Date.now().toString(16).slice(-6)}`;
let eventSource = null;
let heartbeatTimer = null;
let byeSent = false;

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message || code || `HTTP ${status}`);
    this.status = status;
    this.code = code || "ERROR";
  }
}

export async function bootstrapSession() {
  const params = new URLSearchParams(window.location.search);
  const boot = params.get("boot");
  if (boot) {
    // Exchange one-time boot nonce for HttpOnly cookie + in-memory CSRF token
    const resp = await fetch("/api/bootstrap", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ boot }),
    });
    const cleanUrl = window.location.pathname + window.location.hash;
    window.history.replaceState({}, document.title, cleanUrl);
    if (resp.ok) {
      const payload = await resp.json();
      if (payload.ok && payload.data?.token) {
        csrfToken = payload.data.token;
        return true;
      }
    }
  }
  // Existing cookie refresh path
  const sessResp = await fetch("/api/session", { credentials: "same-origin" });
  if (sessResp.ok) {
    const payload = await sessResp.json();
    if (payload.ok && payload.data?.token) {
      csrfToken = payload.data.token;
      return true;
    }
  }
  return false;
}

export async function apiRequest(method, path, body = undefined) {
  const headers = {};
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (method !== "GET" && method !== "HEAD") {
    headers["X-WadeHub-Token"] = csrfToken;
  }
  const resp = await fetch(path, {
    method,
    credentials: "same-origin",
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let payload = null;
  try {
    payload = await resp.json();
  } catch {
    throw new ApiError(resp.status, "INTERNAL", `响应解析失败 (HTTP ${resp.status})`);
  }
  if (!resp.ok || !payload.ok) {
    const err = payload?.error || {};
    throw new ApiError(resp.status, err.code || "INTERNAL", err.message || `请求失败 (${resp.status})`);
  }
  return payload.data;
}

export const apiGet = (path) => apiRequest("GET", path);
export const apiPost = (path, body = {}) => apiRequest("POST", path, body);
export const apiPut = (path, body = {}) => apiRequest("PUT", path, body);

export function startPresence({ onStatus, onTask, onWatch, onShutdown }) {
  byeSent = false;
  if (eventSource) {
    try { eventSource.close(); } catch { /* noop */ }
  }
  eventSource = new EventSource(`/api/events?clientId=${encodeURIComponent(clientId)}`);
  eventSource.addEventListener("presence", () => onStatus?.("connected"));
  eventSource.addEventListener("task", (evt) => {
    try { onTask?.(JSON.parse(evt.data)); } catch { /* noop */ }
  });
  eventSource.addEventListener("watch", (evt) => {
    try { onWatch?.(JSON.parse(evt.data)); } catch { /* noop */ }
  });
  eventSource.addEventListener("shutdown", () => {
    onStatus?.("disconnected");
    onShutdown?.();
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
  });
  eventSource.onopen = () => onStatus?.("connected");
  eventSource.onerror = () => onStatus?.("disconnected");

  if (heartbeatTimer) clearInterval(heartbeatTimer);
  heartbeatTimer = setInterval(() => {
    if (document.visibilityState === "visible" && csrfToken) {
      fetch("/api/heartbeat", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-WadeHub-Token": csrfToken,
        },
        body: JSON.stringify({ clientId }),
      }).catch(() => {});
    }
  }, 5000);

  window.addEventListener("pagehide", () => {
    if (byeSent || !csrfToken) return;
    byeSent = true;
    try {
      fetch("/api/bye", {
        method: "POST",
        keepalive: true,
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-WadeHub-Token": csrfToken,
        },
        body: JSON.stringify({ clientId }),
      }).catch(() => {});
    } catch { /* best-effort */ }
  });
}

export function getClientId() {
  return clientId;
}
