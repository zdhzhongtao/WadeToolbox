/**
 * 统一 PWA Service Worker 注册辅助（每 App 独立 sw.js，作用域为本 App 目录）：
 * - 开发环境主动注销与当前目录 scope 匹配（或遗留同源根）的 SW，避免从 preview 切回 dev 后读到旧缓存
 * - 生产环境且处于 http(s) 协议下，按传入相对路径（默认 ./sw.js）注册独立 SW
 */
export function registerAppSw(relativeSwPath = './sw.js'): void {
  if (!('serviceWorker' in navigator)) return

  const swUrl = new URL(relativeSwPath, document.baseURI)
  const scopeUrl = new URL('./', swUrl).toString()

  if (!import.meta.env.PROD) {
    navigator.serviceWorker
      .getRegistrations?.()
      .then((rs) =>
        rs
          .filter((r) => r.scope === scopeUrl || r.scope.startsWith(scopeUrl))
          .forEach((r) => r.unregister()),
      )
      .catch(() => {})
    return
  }

  if (!location.protocol.startsWith('http')) return

  window.addEventListener('load', () => {
    navigator.serviceWorker
      .register(swUrl.toString(), { scope: scopeUrl })
      .catch(() => {
        /* 某些内嵌浏览器不支持 SW，忽略 */
      })
  })
}
