"""Inline pure-offline responsive mobile Web UI (zero CDN, strict DOM API)."""

from __future__ import annotations

import html


_COMMON_CSS = """
:root {
  --bg: #f6f7f9;
  --card: #ffffff;
  --subtle: #eef1f5;
  --text: #111827;
  --muted: #5b6472;
  --border: #dfe4ec;
  --accent: #2563eb;
  --accent-hover: #1d4ed8;
  --apk: #059669;
  --apk-soft: #ecfdf5;
  --apk-border: #a7f3d0;
  --warn: #b45309;
  --warn-soft: #fffbeb;
  --danger: #b91c1c;
  --danger-soft: #fef2f2;
  --radius: 14px;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f141c;
    --card: #171e29;
    --subtle: #202a38;
    --text: #f3f4f6;
    --muted: #9aa4b2;
    --border: #2a3545;
    --accent: #3b82f6;
    --accent-hover: #60a5fa;
    --apk: #10b981;
    --apk-soft: #0c261d;
    --apk-border: #175c43;
    --warn: #f59e0b;
    --warn-soft: #2a210f;
    --danger: #f87171;
    --danger-soft: #2c1517;
  }
}
* { box-sizing: border-box; }
html, body {
  margin: 0; padding: 0;
  background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  font-size: 15px; line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}
.wrap { max-width: 640px; margin: 0 auto; padding: 14px 14px 40px; display: flex; flex-direction: column; gap: 14px; }
.header { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 4px 2px; }
.brand { font-size: 19px; font-weight: 700; letter-spacing: -0.02em; }
.sub { font-size: 12px; color: var(--muted); }
.card {
  background: var(--card); border: 1px solid var(--border);
  border-radius: var(--radius); padding: 14px 15px;
  display: flex; flex-direction: column; gap: 10px;
}
.apk-card {
  background: var(--apk-soft); border: 1.5px solid var(--apk-border);
}
.sec-title { font-size: 14px; font-weight: 700; display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.badge {
  display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 999px;
  font-size: 11px; font-weight: 600; background: var(--subtle); color: var(--muted);
}
.badge-apk { background: var(--apk); color: #fff; }
.badge-watch { background: #2563eb; color: #fff; }
.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 44px; padding: 0 16px; border-radius: 10px;
  border: 1px solid var(--border); background: var(--card); color: var(--text);
  font: inherit; font-size: 14px; font-weight: 600; text-decoration: none; cursor: pointer;
}
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
.btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
.btn-apk { background: var(--apk); border-color: var(--apk); color: #fff; }
.btn-sm { min-height: 34px; padding: 0 12px; font-size: 13px; border-radius: 8px; }
.btn-block { width: 100%; }
.row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.row-between { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.file-item {
  border: 1px solid var(--border); border-radius: 11px; padding: 11px 12px;
  background: var(--bg); display: flex; flex-direction: column; gap: 7px;
}
.file-name { font-weight: 600; word-break: break-all; font-size: 14px; }
.meta { font-size: 12px; color: var(--muted); word-break: break-all; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
.hint {
  font-size: 12px; color: var(--warn); background: var(--warn-soft);
  padding: 8px 10px; border-radius: 9px;
}
.err {
  font-size: 13px; color: var(--danger); background: var(--danger-soft);
  padding: 9px 11px; border-radius: 9px;
}
.input, .textarea {
  width: 100%; padding: 10px 12px; border-radius: 10px;
  border: 1px solid var(--border); background: var(--bg); color: var(--text);
  font: inherit; font-size: 15px; outline: none;
}
.input:focus, .textarea:focus { border-color: var(--accent); }
.pin-input { text-align: center; font-size: 26px; letter-spacing: 0.45em; font-weight: 700; min-height: 54px; }
.textarea { min-height: 76px; resize: vertical; }
.progress-wrap { width: 100%; height: 8px; background: var(--subtle); border-radius: 999px; overflow: hidden; }
.progress-bar { height: 100%; width: 0%; background: var(--accent); transition: width 120ms linear; }
.drop-btn {
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px;
  padding: 18px 12px; border: 1.5px dashed var(--border); border-radius: 12px;
  background: var(--bg); cursor: pointer; text-align: center;
}
.clip-item {
  border: 1px solid var(--border); border-radius: 10px; padding: 10px 11px;
  background: var(--bg); display: flex; flex-direction: column; gap: 6px;
}
.clip-text { white-space: pre-wrap; word-break: break-word; font-size: 14px; }
.clip-text a { color: var(--accent); }
.toast {
  position: fixed; left: 50%; bottom: 18px; transform: translateX(-50%);
  background: #111827; color: #ffffff; padding: 9px 16px; border-radius: 999px;
  font-size: 13px; font-weight: 600; opacity: 0; pointer-events: none; transition: opacity 180ms ease;
}
.toast.show { opacity: 0.94; }
.hidden { display: none !important; }
"""


def render_login_page(pin_len: int = 4, *, error_msg: str = "", locked_sec: int = 0) -> bytes:
    """Render offline PIN verification page (safe escaped values, no inline raw HTML injection)."""
    esc_err = html.escape(error_msg)
    err_block = f'<div class="err" id="err-box">{esc_err}</div>' if error_msg else '<div class="err hidden" id="err-box"></div>'
    disabled_attr = " disabled" if locked_sec > 0 else ""
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>DeskDrop · 输入访问 PIN</title>
<style>{_COMMON_CSS}</style>
</head>
<body>
<div class="wrap" style="padding-top:42px;">
  <div class="card">
    <div style="text-align:center;">
      <div class="brand">DeskDrop 局域网快传</div>
      <div class="sub" style="margin-top:4px;">请输入电脑端显示的 {int(pin_len)} 位访问 PIN 码</div>
    </div>
    {err_block}
    <form method="post" action="/api/auth/pin" id="pin-form" style="display:flex;flex-direction:column;gap:12px;">
      <input class="input pin-input" id="pin-input" name="pin" type="text" inputmode="numeric" pattern="[0-9]*" autocomplete="one-time-code" maxlength="{int(pin_len)}" placeholder="{'•' * int(pin_len)}" required{disabled_attr}>
      <button class="btn btn-primary btn-block" id="pin-submit" type="submit"{disabled_attr}>验证并进入</button>
    </form>
    <div class="sub" style="text-align:center;">连续输错 5 次将锁定 60 秒 · 局域网直连不经云端</div>
  </div>
</div>
<script>
(function() {{
  const form = document.getElementById("pin-form");
  const input = document.getElementById("pin-input");
  const errBox = document.getElementById("err-box");
  const submit = document.getElementById("pin-submit");
  form.addEventListener("submit", function(ev) {{
    ev.preventDefault();
    const pin = (input.value || "").trim();
    if (!pin) return;
    submit.disabled = true;
    fetch("/api/auth/pin", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json", "Accept": "application/json" }},
      body: JSON.stringify({{ pin: pin }}),
      credentials: "same-origin"
    }}).then(function(resp) {{
      return resp.json().then(function(body) {{ return {{ status: resp.status, body: body }}; }});
    }}).then(function(res) {{
      if (res.status === 200 && res.body && res.body.ok) {{
        window.location.replace("/");
        return;
      }}
      errBox.textContent = (res.body && res.body.error) || "验证失败，请重试";
      errBox.classList.remove("hidden");
      submit.disabled = (res.status === 429);
      input.select();
    }}).catch(function() {{
      errBox.textContent = "网络请求失败，请检查是否仍在同一 Wi-Fi";
      errBox.classList.remove("hidden");
      submit.disabled = false;
    }});
  }});
}})();
</script>
</body>
</html>
"""
    return doc.encode("utf-8")


def render_app_page(*, mode: str = "both", watch: bool = False, max_file_gb: float = 4.0) -> bytes:
    """Render offline responsive mobile transfer page (strictly DOM API)."""
    can_download = mode in ("both", "send-only")
    can_upload = mode in ("both", "recv-only")
    mode_label = {"both": "双向互传", "send-only": "仅下载", "recv-only": "仅上传"}.get(mode, "双向互传")
    watch_badge = '<span class="badge badge-watch">热更监听中</span>' if watch else ""

    dl_section_cls = "" if can_download else " hidden"
    ul_section_cls = "" if can_upload else " hidden"

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>DeskDrop · 局域网无损快传</title>
<style>{_COMMON_CSS}</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div>
      <div class="brand">DeskDrop</div>
      <div class="sub">纯离线局域网直连 · 原图/视频无损传输</div>
    </div>
    <div class="row">
      <span class="badge">{html.escape(mode_label)}</span>
      {watch_badge}
      <button class="btn btn-sm" id="refresh-btn" type="button">刷新</button>
    </div>
  </div>

  <div id="apk-container"></div>

  <section class="card{dl_section_cls}" id="download-section">
    <div class="sec-title">
      <span>电脑发送的文件</span>
      <span class="badge" id="file-count">0 项</span>
    </div>
    <div id="file-list"></div>
  </section>

  <section class="card{ul_section_cls}" id="upload-section">
    <div class="sec-title">
      <span>上传原图 / 视频 / 文件到电脑</span>
      <span class="badge">单文件 ≤ {html.escape(f"{max_file_gb:g}")} GB</span>
    </div>
    <label class="drop-btn" for="file-picker">
      <strong style="font-size:15px;">点击选择文件或相册原图</strong>
      <span class="sub">支持多选 · 原始字节流式上传不压缩</span>
    </label>
    <input class="hidden" id="file-picker" type="file" multiple>
    <div id="upload-progress-area" class="hidden" style="display:flex;flex-direction:column;gap:6px;">
      <div class="row-between">
        <span class="sub" id="upload-status-text">准备上传...</span>
        <span class="sub" id="upload-speed-text"></span>
      </div>
      <div class="progress-wrap"><div class="progress-bar" id="upload-bar"></div></div>
    </div>
    <details style="font-size:12px;color:var(--muted);">
      <summary style="cursor:pointer;">旧版浏览器表单兜底上传</summary>
      <form method="post" action="/api/upload" enctype="multipart/form-data" style="margin-top:8px;display:flex;flex-direction:column;gap:8px;">
        <input type="file" name="files" multiple required>
        <button class="btn btn-sm" type="submit">表单上传</button>
      </form>
    </details>
    <div id="received-wrap" class="hidden" style="display:flex;flex-direction:column;gap:6px;">
      <div class="sub" style="font-weight:600;">本次已传回电脑</div>
      <div id="received-list"></div>
    </div>
  </section>

  <section class="card" id="clipboard-section">
    <div class="sec-title">
      <span>双向剪贴板（仅内存）</span>
      <span class="badge">退出即销毁</span>
    </div>
    <textarea class="textarea" id="clip-input" placeholder="粘贴文字、链接或命令片段发送给电脑..."></textarea>
    <button class="btn btn-primary btn-block" id="clip-send-btn" type="button">发送到电脑</button>
    <div id="clip-list"></div>
  </section>
</div>
<div class="toast" id="toast"></div>

<script>
(function() {{
  const apkContainer = document.getElementById("apk-container");
  const fileList = document.getElementById("file-list");
  const fileCount = document.getElementById("file-count");
  const receivedWrap = document.getElementById("received-wrap");
  const receivedList = document.getElementById("received-list");
  const clipList = document.getElementById("clip-list");
  const clipInput = document.getElementById("clip-input");
  const clipSendBtn = document.getElementById("clip-send-btn");
  const refreshBtn = document.getElementById("refresh-btn");
  const picker = document.getElementById("file-picker");
  const progArea = document.getElementById("upload-progress-area");
  const progBar = document.getElementById("upload-bar");
  const progText = document.getElementById("upload-status-text");
  const progSpeed = document.getElementById("upload-speed-text");
  const toastEl = document.getElementById("toast");

  let toastTimer = null;
  function showToast(msg) {{
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function() {{ toastEl.classList.remove("show"); }}, 2200);
  }}

  function h(tag, attrs, children) {{
    const el = document.createElement(tag);
    if (attrs) {{
      Object.keys(attrs).forEach(function(k) {{
        const v = attrs[k];
        if (v === undefined || v === null || v === false) return;
        if (k === "class") el.className = v;
        else if (k === "text") el.textContent = String(v);
        else if (k === "style") el.style.cssText = String(v);
        else if (k.indexOf("on") === 0 && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
        else el.setAttribute(k, String(v));
      }});
    }}
    const list = Array.isArray(children) ? children : [children];
    list.forEach(function(c) {{
      if (c === undefined || c === null || c === false) return;
      el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
    }});
    return el;
  }}

  function clearNode(node) {{
    while (node.firstChild) node.removeChild(node.firstChild);
  }}

  function fmtBytes(n) {{
    const b = Number(n || 0);
    if (b < 1024) return b + " B";
    if (b < 1024 * 1024) return (b / 1024).toFixed(1) + " KB";
    if (b < 1024 * 1024 * 1024) return (b / (1024 * 1024)).toFixed(2) + " MB";
    return (b / (1024 * 1024 * 1024)).toFixed(2) + " GB";
  }}

  function copyText(text) {{
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(text).then(function() {{
        showToast("已复制");
      }}).catch(function() {{
        fallbackCopy(text);
      }});
      return;
    }}
    fallbackCopy(text);
  }}

  function fallbackCopy(text) {{
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    try {{
      document.execCommand("copy");
      showToast("已复制");
    }} catch (_e) {{
      showToast("复制失败，请长按手动复制");
    }}
    document.body.removeChild(ta);
  }}

  function renderRichText(text) {{
    const frag = document.createDocumentFragment();
    const re = /https?:\\/\\/[^\\s<>"]+/g;
    let last = 0;
    let m;
    while ((m = re.exec(text)) !== null) {{
      if (m.index > last) frag.appendChild(document.createTextNode(text.slice(last, m.index)));
      const url = m[0];
      frag.appendChild(h("a", {{ href: url, target: "_blank", rel: "noopener noreferrer", text: url }}));
      last = m.index + url.length;
    }}
    if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
    return frag;
  }}

  function renderApkCard(f) {{
    const shaShort = f.sha256 ? (f.sha256.slice(0, 16) + "…") : "计算中";
    const metaLines = [
      fmtBytes(f.size) + (f.mtime_iso ? " · " + f.mtime_iso.replace("T", " ").slice(0, 19) : ""),
      "SHA-256: " + shaShort
    ];
    return h("section", {{ class: "card apk-card" }}, [
      h("div", {{ class: "sec-title" }}, [
        h("span", {{ text: "安卓安装包直装" }}),
        h("div", {{ class: "row" }}, [
          h("span", {{ class: "badge badge-apk", text: "APK v" + (f.version_seq || 1) }}),
          f.missing ? h("span", {{ class: "badge", text: "重建中" }}) : null
        ])
      ]),
      h("div", {{ class: "file-name", text: f.name }}),
      h("div", {{ class: "meta", text: metaLines.join("\\n"), style: "white-space:pre-wrap;" }}),
      h("div", {{ class: "row" }}, [
        h("a", {{
          class: "btn btn-apk",
          style: "flex:1 1 auto;",
          href: "/download/" + encodeURIComponent(f.id) + "?v=" + encodeURIComponent(f.version_seq || 1),
          text: "下载并安装 APK"
        }}),
        f.sha256 ? h("button", {{ class: "btn btn-sm", type: "button", text: "复制哈希", onclick: function() {{ copyText(f.sha256); }} }}) : null
      ]),
      h("div", {{ class: "hint", text: "提示：下载完成后直接点击浏览器通知安装；首次需在系统设置允许当前浏览器“安装未知应用”。电脑重新打包后点击右上角“刷新”即可拉取新版。" }})
    ]);
  }}

  function renderFiles(files) {{
    clearNode(apkContainer);
    clearNode(fileList);
    const list = Array.isArray(files) ? files : [];
    const apks = list.filter(function(f) {{ return f.is_apk; }});
    const others = list.filter(function(f) {{ return !f.is_apk; }});
    apks.forEach(function(f) {{ apkContainer.appendChild(renderApkCard(f)); }});
    fileCount.textContent = list.length + " 项";
    if (others.length === 0) {{
      if (apks.length > 0) {{
        fileList.appendChild(h("div", {{ class: "sub", text: "当前仅分享了上方 APK 安装包。" }}));
      }} else {{
        fileList.appendChild(h("div", {{ class: "sub", text: "暂无待下载文件。" }}));
      }}
      return;
    }}
    others.forEach(function(f) {{
      const kindTag = f.is_dir ? ("目录 ZIP · " + (f.file_count || 0) + " 个文件") : "单文件";
      const shaShort = f.sha256 ? (" · SHA-256: " + f.sha256.slice(0, 12) + "…") : "";
      fileList.appendChild(h("div", {{ class: "file-item" }}, [
        h("div", {{ class: "row-between" }}, [
          h("div", {{ class: "file-name", text: f.name }}),
          h("span", {{ class: "badge", text: kindTag }})
        ]),
        h("div", {{ class: "meta", text: fmtBytes(f.size) + (f.mtime_iso ? " · " + f.mtime_iso.replace("T", " ").slice(0, 19) : "") + shaShort }}),
        h("div", {{ class: "row" }}, [
          h("a", {{
            class: "btn btn-primary btn-sm",
            style: "flex:1 1 auto;",
            href: "/download/" + encodeURIComponent(f.id) + "?v=" + encodeURIComponent(f.version_seq || 1),
            text: f.is_dir ? "流式打包下载 (.zip)" : "无损下载"
          }}),
          f.sha256 ? h("button", {{ class: "btn btn-sm", type: "button", text: "复制哈希", onclick: function() {{ copyText(f.sha256); }} }}) : null
        ])
      ]));
    }});
  }}

  function renderReceived(items) {{
    clearNode(receivedList);
    const list = Array.isArray(items) ? items : [];
    if (list.length === 0) {{
      receivedWrap.classList.add("hidden");
      return;
    }}
    receivedWrap.classList.remove("hidden");
    list.slice(0, 20).forEach(function(r) {{
      receivedList.appendChild(h("div", {{ class: "row-between", style: "padding:4px 0;border-bottom:1px solid var(--border);font-size:12.5px;" }}, [
        h("span", {{ text: r.name, style: "word-break:break-all;" }}),
        h("span", {{ class: "meta", text: fmtBytes(r.size) }})
      ]));
    }});
  }}

  function renderClipboard(items) {{
    clearNode(clipList);
    const list = Array.isArray(items) ? items : [];
    if (list.length === 0) {{
      clipList.appendChild(h("div", {{ class: "sub", text: "暂无会话文字。" }}));
      return;
    }}
    list.forEach(function(item) {{
      const textNode = h("div", {{ class: "clip-text" }});
      textNode.appendChild(renderRichText(item.text || ""));
      clipList.appendChild(h("div", {{ class: "clip-item" }}, [
        h("div", {{ class: "row-between" }}, [
          h("span", {{ class: "badge", text: item.source === "pc" ? "来自电脑" : "来自手机" }}),
          h("button", {{ class: "btn btn-sm", type: "button", text: "一键复制", onclick: function() {{ copyText(item.text || ""); }} }})
        ]),
        textNode
      ]));
    }});
  }}

  function loadState(silent) {{
    return fetch("/api/state", {{ credentials: "same-origin", cache: "no-store" }})
      .then(function(resp) {{
        if (resp.status === 401) {{
          window.location.reload();
          return null;
        }}
        return resp.json();
      }})
      .then(function(data) {{
        if (!data || !data.ok) return;
        renderFiles(data.files);
        renderReceived(data.received);
        renderClipboard(data.clipboard);
        if (!silent) showToast("已刷新");
      }})
      .catch(function() {{
        if (!silent) showToast("刷新失败，请检查网络");
      }});
  }}

  function uploadOne(file, idx, total) {{
    return new Promise(function(resolve, reject) {{
      const xhr = new XMLHttpRequest();
      const started = Date.now();
      xhr.open("POST", "/api/upload", true);
      xhr.withCredentials = true;
      xhr.setRequestHeader("X-Filename", encodeURIComponent(file.name || "file"));
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      progArea.classList.remove("hidden");
      progText.textContent = "(" + (idx + 1) + "/" + total + ") " + file.name;
      progBar.style.width = "0%";
      progSpeed.textContent = "0%";
      xhr.upload.onprogress = function(ev) {{
        if (!ev.lengthComputable) return;
        const pct = Math.min(100, Math.round((ev.loaded / Math.max(1, ev.total)) * 100));
        const sec = Math.max(0.05, (Date.now() - started) / 1000);
        const speed = ev.loaded / sec;
        progBar.style.width = pct + "%";
        progSpeed.textContent = pct + "% · " + fmtBytes(speed) + "/s";
      }};
      xhr.onload = function() {{
        if (xhr.status >= 200 && xhr.status < 300) {{
          progBar.style.width = "100%";
          resolve();
        }} else {{
          let msg = "上传失败 (" + xhr.status + ")";
          try {{
            const parsed = JSON.parse(xhr.responseText);
            if (parsed && parsed.error) msg = parsed.error;
          }} catch (_e) {{}}
          reject(new Error(msg));
        }}
      }};
      xhr.onerror = function() {{ reject(new Error("网络连接中断")); }};
      xhr.send(file);
    }});
  }}

  picker.addEventListener("change", function() {{
    const files = Array.prototype.slice.call(picker.files || []);
    picker.value = "";
    if (!files.length) return;
    let chain = Promise.resolve();
    let okCount = 0;
    files.forEach(function(file, idx) {{
      chain = chain.then(function() {{
        return uploadOne(file, idx, files.length).then(function() {{ okCount += 1; }});
      }});
    }});
    chain.then(function() {{
      progText.textContent = "已完成 " + okCount + " 个文件无损上传";
      progSpeed.textContent = "100%";
      showToast("上传完成（" + okCount + " 个）");
      return loadState(true);
    }}).catch(function(err) {{
      progText.textContent = err.message || "上传失败";
      showToast(err.message || "上传失败");
      return loadState(true);
    }});
  }});

  clipSendBtn.addEventListener("click", function() {{
    const txt = (clipInput.value || "").trim();
    if (!txt) return;
    clipSendBtn.disabled = true;
    fetch("/api/clipboard", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      credentials: "same-origin",
      body: JSON.stringify({{ text: txt }})
    }}).then(function(resp) {{
      return resp.json().then(function(body) {{ return {{ ok: resp.ok, body: body }}; }});
    }}).then(function(res) {{
      if (res.ok && res.body && res.body.ok) {{
        clipInput.value = "";
        showToast("已发送到电脑");
        return loadState(true);
      }}
      showToast((res.body && res.body.error) || "发送失败");
    }}).catch(function() {{
      showToast("发送失败");
    }}).finally(function() {{
      clipSendBtn.disabled = false;
    }});
  }});

  refreshBtn.addEventListener("click", function() {{ loadState(false); }});
  loadState(true);
}})();
</script>
</body>
</html>
"""
    return doc.encode("utf-8")
