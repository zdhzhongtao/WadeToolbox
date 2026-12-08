import './styles/global.css'
import { renderApp } from './app'

const root = document.getElementById('app')
if (root) renderApp(root)

// PWA：只有走 http(s) 才注册 Service Worker；file:// 双击打开本来就没网，不需要。
// 开发时也不注册 —— 否则改代码后拿到的是缓存里的旧模块，很难排查。
const isProd = import.meta.env.PROD
if (!isProd) {
  // 上一次可能已经注册过（从生产切到 dev），主动清掉
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.getRegistrations?.().then((rs) => rs.forEach((r) => r.unregister())).catch(() => {})
  }
} else if ('serviceWorker' in navigator && location.protocol.startsWith('http')) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('./sw.js', { scope: './' }).catch(() => {
      /* 注册失败不影响使用 */
    })
  })
}
