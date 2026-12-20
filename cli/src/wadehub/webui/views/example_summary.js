// Example sandboxed custom view demonstrating theme sync and postMessage render/run protocol.
// Runs inside sandbox="allow-scripts" iframe with no Cookie, CSRF token, or same-origin API access.

const root = document.getElementById("view-root");

window.addEventListener("message", (evt) => {
  const msg = evt.data;
  if (!msg || msg.type !== "render") return;
  if (msg.theme === "dark" || msg.theme === "light") {
    document.documentElement.setAttribute("data-theme", msg.theme);
  }
  while (root.firstChild) root.removeChild(root.firstChild);
  const title = document.createElement("h3");
  title.style.margin = "0 0 8px 0";
  title.textContent = "自定义视图沙箱示例";
  const pre = document.createElement("pre");
  pre.style.margin = "0";
  pre.style.whiteSpace = "pre-wrap";
  pre.textContent = JSON.stringify(msg.data ?? {}, null, 2);
  root.appendChild(title);
  root.appendChild(pre);
});
